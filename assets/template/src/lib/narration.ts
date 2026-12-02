// assets/template/src/lib/narration.ts
import { scenes, SceneId } from "../timeline";
import { FPS } from "../tokens";
import { VIDEO_KIND, VOICE, VOICE_LUFS, VoiceLine } from "../voice";
import { lineFrames, musicLevel } from "./narration-math";

/** `start` is the line's first frame in its scene, and `from` is its first frame in the whole video. */
export type PlacedLine = VoiceLine & { start: number; from: number; frames: number };

const place = (): PlacedLine[] => {
    const out: PlacedLine[] = [];
    for (const id of new Set(VOICE.map((l) => l.scene))) {
        const scene = scenes[id as SceneId];
        if (!scene) throw new Error(`Narration uses scene "${id}", which isn't in timeline.json. Run voice.py verify.`);
        const lines = VOICE.filter((l) => l.scene === id);
        const spots = lineFrames(lines.map((l): [number, number] => [l.lead, l.duration]), FPS);
        lines.forEach((l, i) => out.push({ ...l, start: spots[i][0], from: scene.from + spots[i][0], frames: spots[i][1] }));
    }
    return out;
};

/** Every narration line, in the order it's spoken. */
export const LINES = place();
const SPANS = LINES.map((l) => ({ start: l.from, end: l.from + l.frames }));

/** Music volume for this frame, before the fade-out. Exactly 1 when there's no narration. */
export const musicGain = (frame: number) => musicLevel(frame, SPANS, VIDEO_KIND, VOICE_LUFS, FPS);

/** The frame in its scene when a line starts. Use it when the line has no word times. */
export const lineFrame = (id: string): number => {
    const line = LINES.find((l) => l.id === id);
    if (!line) throw new Error(`There's no narration line "${id}".`);
    return line.start;
};

/** The frame in its scene when word `n` (from 0) of a line starts. Start visuals 1-2 frames earlier. */
export const wordFrame = (id: string, n: number): number => {
    const start = lineFrame(id);
    const word = LINES.find((l) => l.id === id)?.words[n];
    if (!word) throw new Error(`Line "${id}" has no time for word ${n}. Use lineFrame("${id}") instead of guessing.`);
    return Math.floor(start + word.start * FPS + 0.5);
};
