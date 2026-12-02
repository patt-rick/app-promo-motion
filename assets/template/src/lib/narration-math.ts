// assets/template/src/lib/narration-math.ts
// Narration timing and music level. No imports, so `node --test` can run this file directly.
// lineFrames must give the same results as line_frames() in scripts/voicelib/timing.py (tests/line_frames.json checks both).

export type Span = { start: number; end: number }; // frames in the whole video; end is the first frame after the line
export type Kind = "promo" | "tutorial";

const MUSIC_LUFS = -14; // level of music.wav from compose.py and beats.py
const FADE = 6;
const UNDER: Record<Kind, number> = { promo: 13, tutorial: 20 }; // dB below the voice

const gain = (db: number) => 10 ** (db / 20);

/** [lead, duration] in seconds -> [start frame within the scene, frames]. Adds up in seconds, then rounds once. */
export const lineFrames = (lines: [number, number][], fps: number): [number, number][] => {
    let t = 0;
    return lines.map(([lead, duration]) => {
        t += lead;
        const placed: [number, number] = [Math.floor(t * fps + 0.5), Math.ceil(duration * fps - 1e-6)];
        t += duration;
        return placed;
    });
};

/** Music volume at `frame`. `spans` must be in order. With no lines it's exactly 1. */
export const musicLevel = (frame: number, spans: Span[], kind: Kind, voiceLufs: number, fps: number): number => {
    if (spans.length === 0) return 1;
    const low = gain(voiceLufs - UNDER[kind] - MUSIC_LUFS);
    if (kind === "tutorial") return low;
    const high = Math.min(1, gain(voiceLufs - MUSIC_LUFS));
    let distance = Infinity; // frames to the nearest speech
    spans.forEach(({ start, end }, i) => {
        const next = spans[i + 1];
        const until = next && next.start - end < fps ? next.start : end; // stay low in gaps under 1 second
        distance = Math.min(distance, Math.max(0, start - frame, frame - until));
    });
    return low + (high - low) * Math.min(1, distance / FADE);
};
