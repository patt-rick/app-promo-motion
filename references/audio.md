# Audio

The user's harshest note was "the sound was the terrible part". Sound is half the perceived quality.
Never ship the first thing that makes noise, and measure, because you can't listen.

All timing comes from the project's `timeline.json`:
```json
{ "bpm": 120, "music": "generated", "style": "groove",
  "scenes": { "hook": [0, 5], "featureA": [5, 14], "featureB": [14, 21], "end": [21, 28] } }
```
For a tutorial without music, use `"music": "none"` and keep `BEAT_FRAMES` empty.

## Option A: generated soundtrack (nothing to license)
`python <skill>/scripts/compose.py`, run from the project root, writes `public/audio/music.wav`
(−14 LUFS, −1.3 dBTP) plus `tap/ding/whoosh/coin.wav`.
- Arrangement follows the scenes: cuts are the scene starts, the groove **drops** at the second scene's
  start (after the hook), and the final chord **hits** at the last scene's start (the end card).
  (End-card start − second scene's start) must be a multiple of 4 beats and at least 8. The script
  says exactly what to change if not.
- `style` sets the energy, all with the same harmony, melody and mastering:
  - `groove`: Afro-house/amapiano feel (four-on-the-floor, syncopated log-drum bass, shakers, claps,
    fills). Upbeat consumer apps.
  - `minimal`: a steady kick, plain bass, light shakers, rim backbeat, sparse stabs. SaaS, B2B, productivity.
  - `calm`: no groove drums, a soft kick on bar downbeats, sustained bass, warm pads and marimba.
    Premium, wellness, finance-trust. Its cuts are deliberately soft, so the onset report flags them; that's expected.
- Optional overrides in `timeline.json`: `groove_start`, `groove_end`, `crash_beats`, `fill_beats`,
  `open_hat_beats`, `swell_beats`, `kick_gap_beats` (omit them or leave them empty for the defaults).
- Check the printed report: integrated LUFS, true peak, and **onset error per cut** (under 5 ms on groove
  and minimal cuts). Render a spectrogram (`ffmpeg -lavfi showspectrumpic=s=1200x400:scale=sqrt`) and read
  it: band-limited percussion, no noise walls, no aliasing lines.
- The harmony is fixed (A minor, Am9 → Fmaj9 → Cmaj9 → G). If the brand needs a very different
  sound (orchestral, rock, lo-fi), recommend the user's own track over rewriting the synth.

## Option B: the user's own track (the default for non-consumer brands, if they have one)
They must have the rights to use it; ask once, briefly.
```bash
python <skill>/scripts/beats.py path/to/track.mp3 --seconds 30 [--start 12.5]
```
- Detects tempo (70–180 BPM) and each beat, estimates the downbeat, finds the **drop** (the biggest
  rise in bass-weighted energy), trims so beat 0 is frame 0, and loudness-normalises to −14 LUFS /
  −1.5 dBTP into `public/audio/music.wav`.
- Writes `src/beats.ts` (`BEAT_FRAMES`, so every cut lands on a real beat even if the tempo drifts) and
  sets `"bpm"` and `"music": "custom"` in `timeline.json`. For the UI sound effects, run
  `python <skill>/scripts/compose.py --sfx-only`, which leaves the music untouched.
- Then size the scenes in seconds (2.5–4.5 s) at the reported BPM, and put the hero reveal on the
  reported drop. Use `--start` to skip a slow intro.
- If it says the timeline needs more beats than were detected, raise `--seconds` or shorten the scenes.
- If it prints a WARNING (weak or unsteady pulse), choose cuts by phrase from the loudness curve, or
  recommend the generated track. Tempo can lock at half or double: the report prints both alternatives.
- Measured on test tracks: tempo within 0.1 BPM, average beat offset 0–5 ms, worst beats about 1 frame.

## UI sound effects and mixing
- A long one-shot scene (a morph chain) has no cuts for the music to mark: add its state changes to
  `crash_beats` (and optionally `fill_beats`) in `timeline.json` so the track still moves with the picture.
- Align each effect by its **peak**, not its file start: tap/coin peaks are within the first frame, a ding's
  attack about 1 f in; schedule the effect 0–2 f before the visual hit.
- Place them at the **exact frames** of real events from the timing sheets: tap, notification ding,
  result/confirm coin, whoosh on whips, zoom seams and fly-ins (not on every `curve` seam). At most one every 0.5 s.
- Volumes under a −14 LUFS track: taps 0.3–0.4, results 0.3–0.35, whooshes 0.2–0.25, everything ≤ 0.4.
- **Accent, don't narrate.** One cue per visible event. A sound that repeats (taps) changes on every repeat:
  pitch steps (`toneFrequency` 1.0, 1.06, 1.12…) and ±0.05 volume; any other identical sound at most twice in 30 s
  (the same ding on every click is a template tell). Continuous motion (drifts, camera pushes, morphs settling) stays silent.
  At most **one riser and one impact** per video, the riser ending exactly on the impact (the hero reveal or the drop).
- **Musical SFX:** tonal cues (dings, pops) stay in the track's key (A minor for the generated track). In a
  sequence of pops (a stack dealing in, chips appearing) raise each one's pitch a step
  (`<Audio toneFrequency>` 1.0, 1.06, 1.12…; it works only in the final render, not the Studio preview), and the
  payoff resolves it.
- **Pan follows position:** a sound for an element on the left of the frame sits slightly left. Remotion has no
  pan control, so pre-render a panned copy with ffmpeg (`-af "pan=stereo|c0=0.8*c0|c1=0.5*c1"`) if it matters.
- A quiet SFX file can't be fixed with volume. If its first 100 ms sits more than ~12 dB under its peak, trim
  it to the first transient or replace it.
- **Leave a breath** before the biggest moment: ~0.3–0.5 s of thinned-out music makes the hit land. With the
  generated track, put that gap in `kick_gap_beats` (drums drop out) right before the hero beat; with a custom
  track, keyframe the `<Audio>` `volume` down 6–10 dB over it (`interpolate`, 4 f ramps). The busiest moment
  isn't the loudest.
- `Promo.tsx` fades the music over the last 15 frames. That's harmless on the generated track, which
  rings out past the end, and needed on custom tracks.
- After rendering, `qc.sh` prints loudness and peak: target about −14 LUFS and at most −1 dB. Peaks at
  0.0 dB mean stacked effects; lower them.
- **Mastering the final mix:** a sparse mix can't reach −14 LUFS without crushing, so add sustained sound
  instead of gain. To re-master a narrated mix, use `voice.py master`. For other mixes, measure the loudness,
  then use fixed gain and a limiter:
  `volume=<gain>dB,aresample=192000,alimiter=limit=0.79:level=disabled:latency=1,aresample=48000`, with
  `-c:a aac -b:a 320k -ar 48000`. Don't use `loudnorm` here, even with `linear=true`: it can switch to dynamic
  gain, raise the peaks, and change the sample rate. Without `latency=1`, the limiter delayed the test audio by 5 ms. Measure on the
  delivered MP4: AAC encoding adds ~0.5 dB of true peak.
- Grid precision: with the generated track, `frameOf` rounds beats to frames. That's exact when
  1800/BPM is a whole number (120 BPM: 15 frames) and within half a frame otherwise. Fine for
  cuts; keep effects on clip-event frames.

## Narration
One narrator, from ElevenLabs or the user's own audio files. Promos must still make sense on mute. For tutorials,
read `tutorial.md` too. Never ship the computer's built-in text-to-speech. Narration is English only for now.
**Kokoro isn't supported yet.** `make` stops if `provider` is `kokoro`, so use ElevenLabs or the user's own files.

**1. Ask what the video is for.** Any video for a business, a client, or a product that earns money (including from a
paid tier or ads) is `commercial`, even if the video itself earns nothing. If unsure, use `commercial`.

| Source | Use |
|---|---|
| ElevenLabs Free | Personal, non-commercial videos only. The published **title** must include "elevenlabs.io" or "11.ai". Upgrading later doesn't cover this audio |
| ElevenLabs paid plan | Personal or commercial, if the audio was made while the plan was paid. Check the current terms |
| The user's own recording | Whatever they have the rights for; ask once |

Plans change, so check ElevenLabs' current terms. Tell the user that the script is sent to ElevenLabs, and never
put personal or customer data in it.

**2. Set up ElevenLabs (once).** The user creates a key that can only access Text to Speech, with a credit limit if
their account offers one. In their own editor, they put it in the `.env` next to `SKILL.md`, as
`ELEVENLABS_API_KEY=...`. They can also set that name in their environment, which is used first. **Never open any
`.env*` file or ask for the key in chat.** If the skill folder is in a Git repo, Git must ignore its `.env`, or `voice.py` stops.

**Explain this before anyone starts Remotion Studio or renders anything, including stills: never put the key in the
project's `.env`, `.env.local` or any other `.env*` file, even if Git ignores it.** Remotion loads the project's `.env` (or `.env.local` if there's
no `.env`) and can expose every value to the pages it renders. Studio also writes the values into its page, and other
devices on the network may be able to open that page. Choosing a different env file for Remotion isn't a full fix.
- **If Studio or a render has already run with the key in the project**, the user must create a new key, revoke the
  old one, remove the key from the project and put the new one next to `SKILL.md`. If neither has run, they move
  the key there.
- `make` stops before sending anything if it needs the key and finds one in the project's `.env` or `.env.local`. `verify`
  and `master` also stop. **None of them can stop someone running Remotion directly**, so don't rely on them to catch this first.
- **`check`, `fit` and a `make` that needs no key don't run this check.** If they succeed, that doesn't mean the project is
  safe to use with Remotion. The check also can't find the key under another name.
- If the name is in the file but there's no key, the user should remove the whole `ELEVENLABS_API_KEY` entry in their own
  editor. The command can still stop for an entry that looks blank, such as `ELEVENLABS_API_KEY:` directly above another
  setting. Never open the file for them.
- Run Remotion from the project, never the skill folder. The project and skill folders must be separate.
- Never give a variable that holds this key a name starting with `REMOTION_`, because Remotion shares those too.

Default and Voice Library voices may not work on Free. One user's saved Voice Design voice
worked on Free in December 2026, but that doesn't mean it will work on every account. Saving a voice gives it an
ID, which isn't secret. Test a new setup with one short line, and ask before sending it.

**3. Write `narration.json`** in the project, with a minimum length for **every** scene:
```json
{
  "kind": "promo", "use": "personal",
  "provider": "elevenlabs", "plan": "free", "voice": "<voice id>", "model": "eleven_v4",
  "approved": { "maxSeconds": 30, "minSceneSeconds": { "hook": 2.5, "featureA": 4.5, "featureB": 3.5, "end": 3.5 } },
  "lines": [
    { "id": "hook", "scene": "hook", "text": "Know where every dollar goes." },
    { "id": "files", "scene": "featureA", "text": "Acme files your receipts.", "say": "Ack-mee files your receipts.", "lead": 0.5 }
  ]
}
```
- `lead` is the silence before a line: after the scene starts, or after the line before it. `say` fixes
  pronunciation. A scene can have several lines. Changing a line's `id` makes new audio, which costs credits.
- `plan` is the plan **when the audio was made**. Only change the `approved` lengths when the user approves them.
- **Your own files:** use `"provider": "file"`, set `source` to `recording`, `elevenlabs` or `other`, and add a
  `file` to each line. ElevenLabs website audio also needs `plan`, and follows the same limits. `words` (a list of
  `{ "word", "start", "end" }`, in seconds) is optional. Without it, match visuals to whole lines.
- Write for the ear: short words, one clause per **line**, and numbers written as they're spoken. Aim for at most 3 words
  per second in a promo, or 2.5 in a tutorial. Make a promo's main claim in the first 10 seconds.
- The headline and the spoken line make the same point in different words, never two different claims.

**4. Make it** from the project folder, using `python <skill>/scripts/voice.py`:
- `check` shows what's needed and how many characters it would send. This isn't a credit estimate.
- `make --max-chars N` uses the number the user approved. Your own files don't need it. Unchanged lines are reused.
  `--redo <id>` makes another take (which uses more characters), and `--take <id>=1` switches back for free.
- **`--max-chars` is the limit for one run, and only covers the work the user approved.** It isn't extra approval for
  later edits, retakes or retries. Get approval for any new characters.
- If a run fails, read the whole error before you do anything else, then use the table below. **If it says a request may
  have used credits, stop and ask the user.** Never repeat that command, or any other that needs new audio, until they approve.
- **A server or gateway error may have used credits, even if the whole reply arrived:** ElevenLabs may have already done
  the work. This includes HTTP 408, every 5xx (such as 504 or 524), timeouts, dropped connections and cut-off replies. Tell
  the user, and let them check their ElevenLabs usage or history. Only send it again with their approval. Claude never
  moves or deletes `.voice/sending.json` on its own.
- Give the user the WAV paths, and wait for their approval. Ask them to check names and unusual words.
- `fit` suggests scene lengths and changes nothing. If the video is too long, shorten the script.
- `verify` runs the final checks. Run it again whenever the script, audio, music or scenes change.

**Keep both `.voice/` and `voice.lock.json`.** `.voice/` (git-ignored) holds Free records as well as audio. If you delete
it, you lose those records and have to pay to remake the takes. Commit `voice.lock.json`, and never edit or delete
it. If you restore it from Git, keep `.voice/` and run `make` before `verify` or `master`.

**Never edit, restore or move `voice.lock.json` or anything in `.voice/` while `make` or `--correct-to-free` is running.** On
Windows, if another program has a file open, `voice.py` briefly retries replacing that file. **That never resends a
request.** It stops if it sees that the file has changed, but a change at the wrong moment could still be overwritten.

**This doesn't protect against power cuts or system crashes.** `voice.py` asks the system to write its records and new
audio to the disk, but a new or renamed file can still be lost. On macOS and Linux, it also syncs their folders, but that's
only been tested with simulated calls on Windows. **Windows has no folder-sync guarantee**, so folder changes may not be saved.
After a power cut or crash during `make`, the request may have used credits, **even if there's no `sending.json`**. Before
any run that needs new audio, let the user check their ElevenLabs usage or history, and get their approval.

**The checks can't catch everything.** They can't detect a wrong first answer, so don't guess the plan. They also
can't detect deleted or edited records, a new project, re-encoded audio, or Free records missing from a fresh clone
without `.voice/`. Incomplete Free audio whose hash was never recorded can't be recognised if it's moved out and imported
under the wrong label. Never use any of these to get around the rules.

**5. Match visuals to words.** `wordFrame(id, n)` and `lineFrame(id)` in `lib/narration.ts` give frames from the
scene's start. Text and reveals lead their word by 1–2 f. Make each press land on its verb: set `Tap`'s `at` to the verb's frame; its press starts 4 f earlier. For other controls, start early enough that the press lands on that frame.
**With ElevenLabs v4, use `lineFrame`** and start each line with its action. In one test, v4's word times were compared
with 26 clear sound starts after pauses, detected automatically. Nobody has compared them by ear. 24 were within
100 ms, but the worst were 130 and 150 ms out. Use `wordFrame` only with word times that have been checked.

**6. Mix.** The music level is automatic:
- **Promos:** 13 dB below the voice under speech, and never louder than the voice between lines.
- **Tutorials:** 20 dB below the voice throughout, or no music.

Sound effects aren't lowered automatically, so put them between lines or turn them down. Put a promo's payoff
sound in the pause before the line that names it. After rendering, use `voice.py master in.mp4 out.mp4`. If it says
the mix is clipped, lower the mix or sound effects, and render again.

| Problem | Fix |
|---|---|
| `ELEVENLABS_API_KEY isn't set` | The user checks that the `.env` next to `SKILL.md` is saved and has their key. **Never put it in the project** |
| `Remotion can expose every value in this file` | The command that stopped sent nothing. **Don't start Studio or render.** In their own editor, the user removes the whole `ELEVENLABS_API_KEY` entry from the project file named in the error, even if there's no key. If there's a key, they put it in the `.env` next to `SKILL.md`. If Studio or a render has run with it in the project, they create a new key, revoke the old one, and put the new one there instead. Never open either file or ask for the key |
| The project's `.env` or `.env.local` `can't be read` | The command that stopped sent nothing. The user checks the file named in the error, and makes sure it doesn't have the key. Never open it yourself |
| `Use a separate project` | The command that stopped sent nothing. Move the video project out of the skill folder, or make a new one with `new_project.sh`. Never run Remotion from the skill folder |
| Git doesn't ignore the skill's `.env` | Add `.env` to the `.gitignore` named in the error. Never skip this check, or move the key to the project |
| `insufficient_credits` | Ask the user to check their account and the key's limit |
| `voice_access_denied` or `subscription_required` | The plan may not allow that voice. Ask the user; never try to get around it |
| No word times | Use `lineFrame`. Never guess |
| `voice.py fit` says the video is too long | Shorten the script and make the changed lines again. Don't speed up the voice |
| The audio or a WAV is already recorded as Free | Make new audio, with the user's approval for any new characters. Never relabel it |
| Audio is saved as made on a paid plan, but the project says `free` | Nothing was sent. Ask which is right. If **all** this project's ElevenLabs audio was really made on Free, use `make --correct-to-free`. It's free but can't be undone. If it really was paid, set `plan` back to `paid`, or start a new project for Free audio |
| A request **may have used credits** (a server or gateway error such as HTTP 408 or any 5xx, a timeout, a dropped connection, a cut-off reply, a killed run or a `sending.json` error) | Tell the user. Never repeat the command, and never move or delete `.voice/sending.json` without the user's approval. Ask them to check their ElevenLabs usage or history, and tell them how many characters a new request needs. **Only after they approve that new request:** move only the `sending.json` at the path in the error out of the project (don't delete it), then run the approved command with `--max-chars` set to the approved number. Moving it can't recover lost audio or refund credits. Until then, runs that need new audio stop. `make` still works if it only uses saved takes, `--take`, your own files or `--correct-to-free`, unless an API take is incomplete |
| New audio arrived and was **fully saved** ("Already made"), but the run failed | If the error says to run plain `make`, fix the problem, then run it **without `--redo`**. It uses that audio with no new requests for those lines. If other lines need new audio, get approval first. If the error also says a request may have used credits, follow that row instead. If a take can't be used, follow that row instead |
| New audio arrived but is **incomplete or wasn't saved** | Keep everything, including the take's folder and `sending.json`. Moving the take and sending a new request are **two separate decisions**, so ask for each approval separately. Approving one never approves the other. **1. Moving the take:** say that the project could lose paid audio and the record of the plan it was made on, including that it was made on Free. If they agree, move only the folder named in the error (if there is one) out of the project, and keep it. **Moved Free audio must never be imported as paid, `recording` or `other`.** Never import any moved audio under another label. Moving the take doesn't allow a new request, so leave `sending.json` where it is. **2. Sending a new request:** let them check their ElevenLabs usage or history, and get approval for the exact number of characters. Only then move `sending.json`, if it's there. If the error names a take folder, they must also have agreed to move it |
| A take **can't be used** (silent or can't be read) | Nothing was deleted, and plain `make` won't fix it. If the error suggests an older take, use that exact `--take <id>=<n>`. For your own file, replace it, then run `make`. Otherwise, ask the user before changing the script or sending anything. Don't use `--redo` to get around a waiting take |
| `--correct-to-free` **didn't finish** | Close any locked file. Keep the same ElevenLabs settings, with `"plan": "free"` and `"use": "personal"`, then run `make --correct-to-free` again. Don't run plain `make`, change to `paid`, or delete `.voice/correcting-to-free`. If a file is damaged, follow that row first |
| `make` is **already running** | Wait for the other run. Never delete `.voice/run.lock`; a leftover file doesn't block anything |
| A file in `.voice/` **is damaged** | Use the exact path in the error, and repair or restore that file first. If you can't, tell the user what moving it would lose, and move only what the error names after they agree. **A choice:** loses which take was chosen. **A take's folder:** loses its audio (an API take may cost credits to replace) and maybe the record of its plan, including that it was made on Free. Agreeing to move it doesn't approve a new request. **`import.json`:** loses a backup of where that audio came from. **`sending.json`:** follow the "may have used credits" row. **`sources.json`:** never move or delete it; if it can't be repaired, stop and ask. Never relabel audio, or import it under another label |
| `voice.lock.json` is damaged or can't be read | Read the whole error first. If it says a request may have used credits, or lists new audio, follow that row too. Once nothing is running, restore the lock file from Git and keep `.voice/`. Run `make` before `verify` or `master`, with approval for any new characters. Never delete the lock file |
| `can't use <file>` | Close it in other programs, such as an audio player. If the error says to, run plain `make`. Finished takes are kept, so don't use `--redo` for them again. If `--correct-to-free` stopped, follow that row instead |
| macOS or Linux: `can't use` a project folder, with an input/output or "invalid argument" error | The drive may not support folder syncs, such as some network or shared folders. Nothing was sent. Move the project to a local disk |
| The music wasn't generated for this timeline | Run `compose.py` again |
| A file changed after the video was rendered | Render the video again. This check can't catch every old render, so always do this after a change |
| This recording's peaks are too high | Use a cleaner recording |
| `the skill's .env must be saved as UTF-8` | The user saves the `.env` next to `SKILL.md` again as UTF-8 in their editor |
