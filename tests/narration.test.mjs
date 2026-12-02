// tests/narration.test.mjs
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { lineFrames, musicLevel } from "../assets/template/src/lib/narration-math.ts";

const cases = JSON.parse(readFileSync(new URL("./line_frames.json", import.meta.url), "utf8"));
const db = (x) => 20 * Math.log10(x);
const near = (a, b) => assert.ok(Math.abs(a - b) < 1e-6, `${a} is not ${b}`);
const span = { start: 100, end: 160 };

for (const c of cases) {
    test(`line frames match Python: ${c.name}`, () => assert.deepEqual(lineFrames(c.lines, c.fps), c.expect));
}

test("no lines: the music is never changed", () => {
    for (const kind of ["promo", "tutorial"]) {
        for (const lufs of [-14, -20]) {
            for (let f = 0; f < 900; f++) assert.equal(musicLevel(f, [], kind, lufs, 30), 1);
        }
    }
});

test("promo: 13 dB below the voice under speech, for loud and quiet voices", () => {
    for (const lufs of [-14, -16.6, -20]) {
        for (const f of [100, 130, 159]) near(-14 + db(musicLevel(f, [span], "promo", lufs, 30)), lufs - 13);
    }
});

test("promo: never louder than the voice or the original music", () => {
    near(musicLevel(0, [span], "promo", -14, 30), 1);
    near(musicLevel(0, [span], "promo", -10, 30), 1);
    near(-14 + db(musicLevel(0, [span], "promo", -20, 30)), -20);
});

test("promo: 6-frame fades on both sides", () => {
    const at = (f) => musicLevel(f, [span], "promo", -14, 30);
    near(at(94), 1);
    near(at(160), at(130));
    near(at(166), 1);
    near(at(97), (at(130) + 1) / 2);
    near(at(163), (at(130) + 1) / 2);
    assert.ok(at(93) === 1 && at(95) < 1 && at(165) < 1);
});

test("promo: stays low in gaps under 1 second, and comes back up in longer ones", () => {
    const low = musicLevel(130, [span], "promo", -14, 30);
    near(musicLevel(174, [span, { start: 189, end: 250 }], "promo", -14, 30), low);
    near(musicLevel(175, [span, { start: 190, end: 250 }], "promo", -14, 30), 1);
});

test("promo: speech on the first frame", () => {
    near(musicLevel(0, [{ start: 0, end: 30 }], "promo", -14, 30), 10 ** (-13 / 20));
});

test("tutorial: one level, 20 dB below the voice, for the whole video", () => {
    for (const lufs of [-14, -18]) {
        for (const f of [0, 99, 130, 175, 5000]) near(-14 + db(musicLevel(f, [span], "tutorial", lufs, 30)), lufs - 20);
    }
});
