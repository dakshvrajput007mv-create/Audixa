"""Hybrid topic-shift + pause-gap chapter generation and manual chapter validation."""

from __future__ import annotations

import math
import re
import unicodedata
import uuid
from collections import Counter
from typing import Any

MAX_TITLE_LENGTH = 100
MIN_CHAPTER_GAP_SECONDS = 0.1

# Configurable weights and thresholds for the hybrid chapter boundary score.
PAUSE_THRESHOLD_SECONDS = 1.5
PAUSE_SATURATION_SECONDS = 2.5
TOPIC_SHIFT_WEIGHT = 0.68
PAUSE_WEIGHT = 0.22
TRANSITION_BONUS = 0.25
BOUNDARY_SCORE_THRESHOLD = 0.54

# Token matcher that keeps Latin/digits and Devanagari (including combining matras) intact.
_TOKEN_RE = re.compile(r"[0-9A-Za-z\u0900-\u097F\u0600-\u06FF]+")
_ASCII_WORD_RE = re.compile(r"^[A-Za-z0-9]+$")

# Stopwords and conversational fillers across English, Hinglish, Hindi, and Marathi.
STOPWORDS = frozenset(
    {
        # English articles, pronouns, auxiliaries, prepositions, fillers
        "a", "an", "the", "and", "or", "but", "if", "then", "else", "when", "while",
        "at", "by", "for", "from", "in", "into", "of", "on", "to", "with", "as", "is",
        "am", "are", "was", "were", "be", "been", "being", "have", "has", "had", "do",
        "does", "did", "will", "would", "shall", "should", "can", "could", "may",
        "might", "must", "i", "me", "my", "we", "us", "our", "you", "your", "he",
        "him", "his", "she", "her", "it", "its", "they", "them", "their", "this",
        "that", "these", "those", "there", "here", "what", "which", "who", "whom",
        "how", "why", "where", "all", "any", "both", "each", "more", "most", "some",
        "such", "no", "nor", "not", "only", "own", "same", "so", "than", "too",
        "very", "just", "now", "also", "about", "after", "before", "over", "under",
        "again", "further", "once", "up", "down", "out", "off", "above", "below",
        # Conversational fillers
        "um", "uh", "er", "ah", "hmm", "like", "okay", "ok", "well", "right",
        "yeah", "yes", "actually", "basically", "literally", "honestly", "really",
        "going", "gonna", "wanna", "today", "hello", "hi", "hey", "welcome", "guys",
        "everyone", "folks", "let", "lets", "know", "see", "look", "say", "said",
        "get", "got", "make", "made", "take", "took", "come", "came", "think",
        "mean", "thing", "things", "part", "section", "next", "another", "second",
        "third", "first", "finally", "talk", "talking", "discuss", "discussing", "examine", "explore", "overview",
        # Hinglish fillers & function words
        "haan", "nahi", "kya", "hai", "hain", "tha", "the", "thi", "aur", "toh",
        "bhi", "matlab", "jaise", "yeh", "woh", "ye", "wo", "mein", "hum", "aap",
        "tum", "ka", "ki", "ke", "ko", "se", "par", "abhi", "phir", "chalo", "dekho",
        "baat", "karte", "karna", "karenge", "hota", "hoti", "hote", "agar", "lekin",
        # Hindi Devanagari stopwords & fillers
        "है", "हैं", "था", "थे", "थी", "का", "की", "के", "को", "में", "से", "पर",
        "और", "या", "यह", "वह", "ये", "वे", "हम", "आप", "मैं", "तुम", "कि", "तो",
        "भी", "ही", "नहीं", "क्या", "कैसे", "क्यों", "कब", "कहाँ", "जब", "तब", "अगर",
        "लेकिन", "परंतु", "एक", "इस", "उस", "इन", "उन", "अपने", "अपना", "अपनी",
        "लिए", "साथ", "बाद", "पहले", "अब", "फिर", "चलिए", "देखिए", "बात", "करते",
        "करना", "करेंगे", "होता", "होती", "होते", "गया", "गई", "गए", "रहा", "रही",
        "रहे", "सकता", "सकती", "सकते", "नमस्ते", "स्वागत",
        # Marathi Devanagari stopwords & fillers
        "आहे", "आहेत", "होता", "होती", "होते", "नाही", "आणि", "किंवा", "हे", "ते",
        "हा", "ही", "तो", "ती", "या", "त्या", "मध्ये", "वर", "साठी", "पण", "तर",
        "जर", "मी", "आम्ही", "तुम्ही", "आपण", "काय", "कसे", "का", "केव्हा", "कुठे",
        "एक", "दोन", "आता", "नंतर", "पूर्वी", "सोबत", "बद्दल", "नमस्कार",
    }
)

_TRANSITION_PATTERNS = (
    re.compile(
        r"^(?:now\s+let(?:'s|\s+us)|moving\s+on|next(?:\s+up|\s+topic)?|another\s+(?:important|key)|"
        r"second(?:ly)?|third(?:ly)?|finally|in\s+conclusion|to\s+summarize|let(?:'s|\s+us)\s+(?:now\s+)?(?:talk|look|move|turn)|"
        r"on\s+to\s+the\s+next|switching\s+gears|part\s+(?:two|three|four|\d+))\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:अब\s+बात|अगला\s+विषय|इसके\s+बाद|आखिर\s+में|अंत\s+में|दूसरा|तीसरा|"
        r"आता\s+आपण|पुढील\s+मुद्दा|यानंतर|शेवटी)\b"
    ),
)

_SMALL_TITLE_WORDS = frozenset({"and", "or", "of", "in", "on", "to", "for", "with", "at", "by", "the", "a", "an"})


def _normalize_text(text: str) -> str:
    """Normalize Unicode text without modifying caller-owned segment strings."""
    return unicodedata.normalize("NFKC", text or "").strip()


def _tokenize_content(text: str) -> list[str]:
    """Extract normalized, stopword-filtered content tokens across Latin and Devanagari scripts."""
    norm = _normalize_text(text).casefold()
    tokens: list[str] = []
    for raw in _TOKEN_RE.findall(norm):
        if raw in STOPWORDS:
            continue
        if len(raw) <= 1 and _ASCII_WORD_RE.match(raw):
            continue
        if raw.isdigit():
            continue
        tokens.append(raw)
    return tokens


def _tokenize_title_candidates(text: str) -> list[tuple[str, str]]:
    """Return (normalized_token, original_cased_token) pairs preserving script and acronyms."""
    norm = _normalize_text(text)
    pairs: list[tuple[str, str]] = []
    for raw in _TOKEN_RE.findall(norm):
        folded = raw.casefold()
        if folded in STOPWORDS or folded.isdigit():
            continue
        if len(folded) <= 1 and _ASCII_WORD_RE.match(folded):
            continue
        pairs.append((folded, raw))
    return pairs


def _compute_idf(docs_tokens: list[list[str]]) -> dict[str, float]:
    """Compute smoothed inverse document frequency weights across transcript chunks."""
    num_docs = max(1, len(docs_tokens))
    df: Counter[str] = Counter()
    for tokens in docs_tokens:
        df.update(set(tokens))
    return {
        term: math.log((1.0 + num_docs) / (1.0 + count)) + 1.0
        for term, count in df.items()
    }


def _tfidf_vector(tokens: list[str], idf: dict[str, float]) -> dict[str, float]:
    """Build a normalized TF-IDF term vector for a token list."""
    if not tokens:
        return {}
    counts = Counter(tokens)
    total = float(len(tokens))
    vec = {
        term: (count / total) * idf.get(term, 1.0)
        for term, count in counts.items()
    }
    return vec


def _cosine_similarity(vec_a: dict[str, float], vec_b: dict[str, float]) -> float:
    """Compute cosine similarity in [0.0, 1.0] between two sparse term vectors."""
    if not vec_a or not vec_b:
        return 0.0
    if len(vec_a) > len(vec_b):
        vec_a, vec_b = vec_b, vec_a
    dot = sum(val * vec_b[term] for term, val in vec_a.items() if term in vec_b)
    if dot <= 0.0:
        return 0.0
    norm_a = math.sqrt(sum(v * v for v in vec_a.values()))
    norm_b = math.sqrt(sum(v * v for v in vec_b.values()))
    if norm_a <= 0.0 or norm_b <= 0.0:
        return 0.0
    return max(0.0, min(1.0, dot / (norm_a * norm_b)))


def _has_transition_cue(text: str) -> bool:
    """Return True if a segment begins with an explicit topic-transition phrase."""
    cleaned = _normalize_text(text)
    return any(pattern.search(cleaned) for pattern in _TRANSITION_PATTERNS)


def _duration_policy(duration: float) -> tuple[float, float, int]:
    """Return (min_chapter_spacing_s, min_tail_s, soft_max_chapters) for recording duration."""
    if duration < 30.0:
        return duration, duration, 1
    if duration < 120.0:
        return 18.0, max(10.0, duration * 0.12), 3
    if duration < 300.0:
        return 28.0, 12.0, 5
    if duration < 900.0:
        return 45.0, 15.0, 8
    return 60.0, 20.0, max(8, int(duration // 150))


def _window_tokens_around(
    segments: list[dict[str, Any]],
    seg_tokens: list[list[str]],
    boundary_idx: int,
    window_seconds: float,
) -> tuple[list[str], list[str]]:
    """Gather left and right analytical token windows (~20-40s, min ~14 tokens when available)."""
    boundary_time = float(segments[boundary_idx]["start"])

    left_tokens: list[str] = []
    for i in range(boundary_idx - 1, -1, -1):
        seg_end = float(segments[i]["end"])
        if boundary_time - seg_end > window_seconds and len(left_tokens) >= 14:
            break
        left_tokens.extend(seg_tokens[i])
        if boundary_time - float(segments[i]["start"]) >= window_seconds and len(left_tokens) >= 14:
            break

    right_tokens: list[str] = []
    for i in range(boundary_idx, len(segments)):
        seg_start = float(segments[i]["start"])
        if seg_start - boundary_time > window_seconds and len(right_tokens) >= 14:
            break
        right_tokens.extend(seg_tokens[i])
        if float(segments[i]["end"]) - boundary_time >= window_seconds and len(right_tokens) >= 14:
            break

    return left_tokens, right_tokens


def _format_title_phrase(words: list[str]) -> str:
    """Format an extracted keyword/phrase into a clean title preserving acronyms and scripts."""
    formatted: list[str] = []
    for idx, word in enumerate(words):
        if _ASCII_WORD_RE.match(word):
            if any(ch.isupper() for ch in word[1:]):
                formatted.append(word)
            elif idx > 0 and word.casefold() in _SMALL_TITLE_WORDS:
                formatted.append(word.casefold())
            else:
                formatted.append(word.capitalize())
        else:
            formatted.append(word)
    title = " ".join(formatted).strip()
    if len(title) > MAX_TITLE_LENGTH:
        title = title[:MAX_TITLE_LENGTH].rstrip()
    return title


def _extract_interval_title(
    interval_segments: list[dict[str, Any]],
    idf: dict[str, float],
    chapter_index: int,
    total_chapters: int,
    used_titles: set[str],
) -> str:
    """Derive a concise, transcript-supported chapter title using TF-IDF unigrams and bigrams."""
    if not interval_segments:
        return "Introduction" if chapter_index == 0 else f"Section {chapter_index + 1}"

    token_pairs: list[tuple[str, str]] = []
    for seg in interval_segments:
        token_pairs.extend(_tokenize_title_candidates(str(seg.get("text", ""))))

    if not token_pairs:
        return "Introduction" if chapter_index == 0 else f"Section {chapter_index + 1}"

    unigram_counts = Counter(norm for norm, _ in token_pairs)
    total_terms = max(1, len(token_pairs))
    display_map: dict[str, str] = {}
    for norm, orig in token_pairs:
        if norm not in display_map or (orig.isupper() and len(orig) >= 2):
            display_map[norm] = orig

    # Score unigrams with TF-IDF; when single chapter, rely on TF so core topic words lead.
    unigram_scores: dict[str, float] = {}
    for norm, count in unigram_counts.items():
        tf = count / total_terms
        repeat_bonus = 1.0 + 0.2 * min(count - 1, 4)
        weight = 1.0 if total_chapters == 1 else (0.65 * idf.get(norm, 1.0) + 0.35)
        unigram_scores[norm] = tf * weight * repeat_bonus

    # Score adjacent content-word bigrams within the same segment.
    bigram_counts: Counter[tuple[str, str]] = Counter()
    for seg in interval_segments:
        seg_pairs = _tokenize_title_candidates(str(seg.get("text", "")))
        for a, b in zip(seg_pairs, seg_pairs[1:]):
            if a[0] != b[0]:
                bigram_counts[(a[0], b[0])] += 1

    candidates: list[tuple[float, list[str]]] = []
    for (w1, w2), count in bigram_counts.items():
        avg_idf = 1.0 if total_chapters == 1 else (0.65 * ((idf.get(w1, 1.0) + idf.get(w2, 1.0)) / 2.0) + 0.35)
        tf = count / total_terms
        base_bigram = tf * avg_idf * 1.5 * (1.0 + 0.25 * min(count - 1, 3))
        component_boost = 0.35 * (unigram_scores.get(w1, 0.0) + unigram_scores.get(w2, 0.0))
        candidates.append((base_bigram + component_boost, [display_map[w1], display_map[w2]]))

    for norm, score in unigram_scores.items():
        candidates.append((score, [display_map[norm]]))

    candidates.sort(key=lambda item: item[0], reverse=True)

    chosen_title = ""
    for _score, words in candidates:
        title = _format_title_phrase(words)
        if not title:
            continue
        if title.casefold() not in used_titles:
            chosen_title = title
            break

    if not chosen_title and candidates:
        # Combine top two distinct unigrams if the single top candidate collided.
        top_unigrams = [
            display_map[norm]
            for norm, _ in sorted(unigram_scores.items(), key=lambda x: x[1], reverse=True)[:2]
        ]
        if top_unigrams:
            chosen_title = _format_title_phrase(top_unigrams)

    if chapter_index == 0:
        if total_chapters == 1 and not chosen_title:
            return "Introduction"
        if chosen_title:
            prefixed = f"Introduction: {chosen_title}"
            if len(prefixed) <= MAX_TITLE_LENGTH and prefixed.casefold() not in used_titles:
                return prefixed
            return chosen_title
        return "Introduction"

    return chosen_title or f"Section {chapter_index + 1}"


def _build_coarse_idf(segments: list[dict[str, Any]], seg_tokens: list[list[str]], chunk_sec: float = 25.0) -> dict[str, float]:
    """Group segments into time chunks to compute IDF weights across the recording."""
    if not segments:
        return {}
    chunks: list[list[str]] = []
    current_chunk: list[str] = []
    chunk_start = float(segments[0]["start"])

    for seg, tokens in zip(segments, seg_tokens):
        if float(seg["start"]) - chunk_start >= chunk_sec and current_chunk:
            chunks.append(current_chunk)
            current_chunk = []
            chunk_start = float(seg["start"])
        current_chunk.extend(tokens)
    if current_chunk:
        chunks.append(current_chunk)

    return _compute_idf(chunks)


def _generate_song_chapters(ordered: list[dict[str, Any]], duration: float) -> list[dict[str, Any]]:
    """Conservative section markers for Song/Lyrics mode using vocal pauses and repetition."""
    if duration < 30.0:
        return [
            {
                "id": str(uuid.uuid4()),
                "start": 0.0,
                "end": round(duration, 3),
                "title": "Start",
            }
        ]

    starts: list[tuple[float, str]] = []
    first_vocal = float(ordered[0]["start"])
    if first_vocal >= 5.0 and duration - first_vocal >= 15.0:
        starts.append((0.0, "Intro"))
        starts.append((round(first_vocal, 3), "Vocal Section 1"))
    else:
        starts.append((0.0, "Start"))

    seg_tokens = [_tokenize_content(str(s.get("text", ""))) for s in ordered]
    idf = _build_coarse_idf(ordered, seg_tokens, chunk_sec=20.0)
    seen_vocal_vecs: list[dict[str, float]] = []

    # Seed seen vocal vectors from the opening vocal block so repeated choruses match.
    opening_tokens: list[str] = []
    for j in range(len(ordered)):
        if float(ordered[j]["start"]) - first_vocal > 15.0 and opening_tokens:
            break
        opening_tokens.extend(seg_tokens[j])
    opening_vec = _tfidf_vector(opening_tokens, idf)
    if opening_vec:
        seen_vocal_vecs.append(opening_vec)

    vocal_count = 1
    break_count = 0

    for i in range(1, len(ordered)):
        prev_end = float(ordered[i - 1]["end"])
        cur_start = float(ordered[i]["start"])
        gap = cur_start - prev_end
        elapsed = cur_start - starts[-1][0]
        remaining = duration - cur_start

        if gap >= 3.5 and elapsed >= 15.0 and remaining >= 12.0:
            # Capture vocabulary of upcoming ~15s vocal block to check repetition.
            block_tokens: list[str] = []
            for j in range(i, len(ordered)):
                if float(ordered[j]["start"]) - cur_start > 15.0 and block_tokens:
                    break
                block_tokens.extend(seg_tokens[j])
            cur_vec = _tfidf_vector(block_tokens, idf)
            is_repeat = any(_cosine_similarity(cur_vec, prev_v) >= 0.65 for prev_v in seen_vocal_vecs)
            if cur_vec:
                seen_vocal_vecs.append(cur_vec)

            if gap >= 8.0 and remaining >= 25.0 and break_count < 2:
                break_start = round(prev_end + 0.5, 3)
                if break_start - starts[-1][0] >= 12.0 and cur_start - break_start >= 5.0:
                    starts.append((break_start, "Instrumental Break"))
                    break_count += 1

            if remaining <= max(15.0, duration * 0.18) and cur_start >= duration * 0.72:
                label = "Outro"
            elif is_repeat:
                label = "Repeated Section"
            else:
                vocal_count += 1
                label = f"Vocal Section {vocal_count}"
            starts.append((round(cur_start, 3), label))

    chapters: list[dict[str, Any]] = []
    for idx, (start_t, title) in enumerate(starts):
        end_t = starts[idx + 1][0] if idx + 1 < len(starts) else duration
        if end_t > start_t:
            chapters.append(
                {
                    "id": str(uuid.uuid4()),
                    "start": round(float(start_t), 3),
                    "end": round(float(end_t), 3),
                    "title": title,
                }
            )
    return chapters


def generate_chapters(
    segments: list[dict[str, Any]],
    duration: float,
    mode: str = "speech",
) -> list[dict[str, Any]]:
    """Generate hybrid pause-gap + TF-IDF topic-shift chapters with descriptive titles."""
    if not segments or duration <= 0:
        return []

    ordered = sorted(segments, key=lambda s: float(s["start"]))
    if mode == "song":
        return _generate_song_chapters(ordered, float(duration))

    min_spacing, min_tail, soft_max = _duration_policy(float(duration))
    if soft_max <= 1 or len(ordered) <= 1:
        idf = _build_coarse_idf(
            ordered,
            [_tokenize_content(str(s.get("text", ""))) for s in ordered],
        )
        title = _extract_interval_title(ordered, idf, 0, 1, set())
        return [
            {
                "id": str(uuid.uuid4()),
                "start": 0.0,
                "end": round(float(duration), 3),
                "title": title,
            }
        ]

    seg_tokens = [_tokenize_content(str(s.get("text", ""))) for s in ordered]
    idf = _build_coarse_idf(ordered, seg_tokens, chunk_sec=25.0)
    window_sec = max(20.0, min(40.0, float(duration) / 4.0))

    # Score every segment transition using pause gap, TF-IDF cosine shift, and cue phrases.
    candidates: list[dict[str, Any]] = []
    for i in range(1, len(ordered)):
        cur_start = float(ordered[i]["start"])
        prev_end = float(ordered[i - 1]["end"])
        if cur_start < min_spacing or (float(duration) - cur_start) < min_tail:
            continue

        gap = max(0.0, cur_start - prev_end)
        pause_score = min(1.0, gap / PAUSE_SATURATION_SECONDS) if gap >= PAUSE_THRESHOLD_SECONDS else 0.0

        left_toks, right_toks = _window_tokens_around(ordered, seg_tokens, i, window_sec)
        if len(left_toks) >= 3 and len(right_toks) >= 3:
            left_vec = _tfidf_vector(left_toks, idf)
            right_vec = _tfidf_vector(right_toks, idf)
            cos_sim = _cosine_similarity(left_vec, right_vec)
            left_set, right_set = set(left_toks), set(right_toks)
            overlap_sim = len(left_set & right_set) / float(min(len(left_set), len(right_set)))
            similarity = max(cos_sim, min(1.0, overlap_sim * 1.25))
            topic_shift = 1.0 - similarity
        else:
            topic_shift = 0.0

        cue_bonus = TRANSITION_BONUS if _has_transition_cue(str(ordered[i].get("text", ""))) else 0.0
        combined_score = (TOPIC_SHIFT_WEIGHT * topic_shift) + (PAUSE_WEIGHT * pause_score) + cue_bonus

        if combined_score >= BOUNDARY_SCORE_THRESHOLD:
            candidates.append(
                {
                    "idx": i,
                    "start": round(cur_start, 3),
                    "score": combined_score,
                }
            )

    # Greedily select strongest non-overlapping boundaries respecting min_spacing and soft_max.
    selected: list[dict[str, Any]] = []
    for cand in sorted(candidates, key=lambda c: c["score"], reverse=True):
        if len(selected) >= soft_max - 1:
            break
        if all(abs(cand["start"] - prev["start"]) >= min_spacing for prev in selected):
            selected.append(cand)

    selected.sort(key=lambda c: c["start"])
    starts = [0.0] + [c["start"] for c in selected]
    total_chapters = len(starts)

    # Compute interval-level IDF across the resulting chapters for sharper chapter titles.
    chapter_intervals: list[list[dict[str, Any]]] = []
    for idx, start_t in enumerate(starts):
        end_t = starts[idx + 1] if idx + 1 < total_chapters else float(duration)
        in_interval = [
            seg
            for seg in ordered
            if float(seg["start"]) >= start_t - 0.05 and float(seg["start"]) < end_t
        ]
        chapter_intervals.append(in_interval)

    title_idf = _compute_idf(
        [
            [norm for seg in iv for norm, _ in _tokenize_title_candidates(str(seg.get("text", "")))]
            for iv in chapter_intervals
        ]
    )

    used_titles: set[str] = set()
    chapters: list[dict[str, Any]] = []
    for idx, start_t in enumerate(starts):
        end_t = starts[idx + 1] if idx + 1 < total_chapters else float(duration)
        if end_t <= start_t:
            continue
        title = _extract_interval_title(
            chapter_intervals[idx],
            title_idf,
            idx,
            total_chapters,
            used_titles,
        )
        used_titles.add(title.casefold())
        chapters.append(
            {
                "id": str(uuid.uuid4()),
                "start": round(float(start_t), 3),
                "end": round(float(end_t), 3),
                "title": title,
            }
        )

    return chapters


def validate_chapters(
    raw_chapters: Any,
    duration: float,
) -> list[dict[str, Any]]:
    """Validate manual chapter edits, sort ascending, and derive end times."""
    if not isinstance(raw_chapters, list) or not raw_chapters:
        raise ValueError("Chapters list must not be empty.")
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("Transcript duration must be positive.")

    parsed: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for item in raw_chapters:
        if not isinstance(item, dict):
            raise ValueError("Each chapter must be an object.")
        if "start" not in item or "title" not in item:
            raise ValueError("Each chapter requires 'start' and 'title'.")

        try:
            start_val = float(item["start"])
        except (TypeError, ValueError) as exc:
            raise ValueError("Chapter start time must be numeric.") from exc

        if not math.isfinite(start_val) or start_val < 0 or start_val >= duration:
            raise ValueError("Chapter start time is out of range.")

        raw_title = item["title"]
        if not isinstance(raw_title, str):
            raise ValueError("Chapter title must be a string.")
        title = raw_title.strip()
        if not title:
            raise ValueError("Chapter title cannot be empty.")
        if len(title) > MAX_TITLE_LENGTH:
            raise ValueError(f"Chapter title must be {MAX_TITLE_LENGTH} characters or fewer.")

        ch_id = item.get("id")
        if not isinstance(ch_id, str) or not ch_id.strip() or ch_id in seen_ids:
            ch_id = str(uuid.uuid4())
        else:
            ch_id = ch_id.strip()
        seen_ids.add(ch_id)

        parsed.append({"id": ch_id, "start": round(start_val, 3), "title": title})

    parsed.sort(key=lambda c: c["start"])

    if parsed[0]["start"] > 0.05:
        raise ValueError("A starting chapter at 00:00 is mandatory and cannot be removed.")
    parsed[0]["start"] = 0.0

    for prev, cur in zip(parsed, parsed[1:]):
        if cur["start"] - prev["start"] < MIN_CHAPTER_GAP_SECONDS:
            raise ValueError("Duplicate or overlapping chapter timestamps within 0.1s are not allowed.")

    duration_rounded = round(float(duration), 3)
    canonical: list[dict[str, Any]] = []
    for i, ch in enumerate(parsed):
        end_val = parsed[i + 1]["start"] if i + 1 < len(parsed) else duration_rounded
        if end_val <= ch["start"]:
            raise ValueError("Chapter end time must exceed start time.")
        canonical.append(
            {
                "id": ch["id"],
                "start": ch["start"],
                "end": round(float(end_val), 3),
                "title": ch["title"],
            }
        )

    return canonical
