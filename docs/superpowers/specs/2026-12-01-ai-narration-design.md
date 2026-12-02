# AI narration: design

Status: approved by the user on 2026-12-01, who also asked for longer videos and app tutorials. Those were
added after the Opus review, so the plan review must cover them. Tasks 1–8 of the core plan are built; the rest
isn't. Base commit: `90ad350`.

## Goal

A promo or app tutorial, of any length, can have one spoken narrator alongside its sound effects, on-screen
text and optional music. The voice drives the scene lengths, and any music stays below it. A promo without
narration behaves as it does today.

### Decisions made with the user
- One narrator per video. No dialogue.
- Two AI voice services: ElevenLabs and Kokoro (runs locally, free).
- The user says their videos are personal, so **ElevenLabs Free is their default**. It is suggested only
  **after** a project qualifies as personal under the `use` rule below. Every project asks, because one user
  can make both kinds of video. Under this strict rule, a promo for an app with a paid tier, ads or other
  income is commercial, even if its maker thinks of it as a personal project.
- **Current app (confirmed 2026-12-01):** it makes no money and is for personal use for now, so its videos
  qualify as personal. If that changes, new videos are commercial. Before using an older video to promote
  the app commercially, replace its Free narration with Kokoro, newly generated audio from a paid ElevenLabs
  plan, or the user's own recording. Upgrading doesn't cover the old audio. The delivery message says this too.
- The user hears and approves the voice before scenes are built.
- **ElevenLabs model:** `eleven_v4`, chosen by the user after hearing v2 and v4. It is the default for their
  projects. Their voice ID is kept out of this public repo.
- **Longer videos and tutorials:** videos can be longer than 30 seconds, and the user may make app tutorials.
  There is no fixed limit. Each project has an approved maximum length.

### Out of scope
Multiple speakers, voice cloning, lip sync, dubbing, automatic captions, automatic speech recognition,
looping music that is too short, tutorials without narration, and interactive or branching tutorials. Narration is English only in this version: Kokoro's
token times are English only, and only English will be tested.

## Facts that shape the design

Checked on official pages on 2026-12-01, unless marked as unknown.

**ElevenLabs**
- Free has 10,000 credits a month and includes the text-to-speech API. It "cannot be used for any
  commercial purpose".
- Content published from Free must include "elevenlabs.io" or "11.ai" **in the title**. The docs don't define
  the title of a social post, or say that a description or end card is enough.
- Audio made outside a paid subscription can't be used commercially, even after upgrading.
- The cheapest plan with a commercial licence is Starter, at $6/month.
- `POST /v1/text-to-speech/{voice_id}/with-timestamps` returns base64 audio and **per-character** times.
  Words have to be grouped by us. `alignment` covers the original text and `normalized_alignment` the
  normalised text. Either can be null.
- The endpoint's default model is `eleven_multilingual_v2`. Eleven v4 works on the standard endpoint, but
  the docs don't confirm timestamps for it. It returned them in Gate A.
- Default voices expire on 2026-12-31 and only exist on accounts created before March 2026. Voice Library
  voices can't be used through the API on Free.
- **Confirmed by Gate A:** a Voice Design voice saved on this user's Free account works through the API with
  `mp3_44100_128`. The user confirmed the plan and how the voice was made. This shows it works for one
  account, not that ElevenLabs promises it for every Free account.
- **Unknown:** whether Free accounts can download website audio, and whether v4 supports `previous_text` and
  `next_text`.

**Kokoro**
- The weights and the `kokoro` package are Apache 2.0. The package supports Python 3.10 and can run on a CPU.
- For English, `result.tokens` can carry start and end times in seconds. Times restart for each result, and
  some tokens may have none.
- The normal English install (`misaki[en]`) also installs `espeakng-loader` and `phonemizer-fork`. When
  that fallback loads, it **guesses** the pronunciation of words missing from the dictionary, such as
  product names. Words are skipped only if it fails to load, or is turned off.
- `misaki` is Apache 2.0. `phonemizer-fork` and espeak-ng are GPLv3 or later. PyPI doesn't state a licence
  for `espeakng-loader`. The skill doesn't bundle or share any of them; users install them separately.
  Before the Gate B install, the user is told about these licences, and their effect on generated audio is
  checked and recorded. This spec makes no legal claim about that.
- Its makers report weaker results on short text, especially under 10–20 tokens, and suggest combining it.
- **Unknown:** speed and timing accuracy on this laptop (i5-1135G7, 15.7 GB RAM, no NVIDIA GPU). Gate B
  answers this.

**Long videos**
- Scene timing has no length limit. `compose.py` made a 3-minute `calm` track with 36-second steps in
  about 86 seconds on this laptop. It measured −14.03 LUFS, and the step cuts were within 1 ms. Other styles
  and a full-length video render haven't been tested. Its harmony repeats, so it may feel repetitive.

## Approach

Considered:
1. **One script with a small adapter per voice source (chosen).** Each adapter returns the same data, so
   fitting, mixing and checks don't depend on the source. It matches `beats.py`: a Python script writes a
   WAV and a generated TypeScript file.
2. **A separate script per service.** Each one is simpler, but the timing, caching and checks would be
   duplicated and could drift apart.
3. **Instructions only.** Nothing to maintain, but timing and mixing would be redone by hand for every
   video. The current voice-over section already works this way.

## Files

| File | Purpose |
|---|---|
| `narration.json` (project, written by Claude) | Script and voice choice. Not timing: `timeline.json` is still the only source of scene timing |
| `scripts/voice.py` (new), with its code in `scripts/voicelib/` | Commands: `check`, `make`, `fit`, `verify`, `master` |
| `scripts/voice_kokoro.py` (new) | Runs Kokoro in its own Python environment |
| `assets/template/src/voice.ts` (new) | Empty by default. `voice.py make` overwrites it |
| `assets/template/src/lib/narration-math.ts` (new) | Pure calculations with no imports, so tests can run them directly |
| `assets/template/src/lib/narration.ts` (new) | Connects those calculations to the timeline and `VOICE` |
| `voice.lock.json` (generated, **tracked**) | Input and output hashes, selected takes, and where audio came from. Contains no key |
| `public/audio/voice/<id>.wav` (generated) | One processed file per line |
| `references/tutorial.md` (new) | How to plan, write, time and check a narrated tutorial |
| `.voice/` (generated, git-ignored) | Raw takes and their timings, choices, a second set of source records, any unclear request and the run lock. Deleting it loses Free records, and means paying again to remake ElevenLabs audio |

The script gets its own file because `beats.py` rewrites `timeline.json`. It used the system's default text
encoding, which could corrupt accents on Windows. `beats.py` and `compose.py` now use UTF-8 for `timeline.json`, and
`beats.py` writes `beats.ts` as UTF-8. Older `beats.ts` files with other encodings can still be read. All new code
reads and writes UTF-8 explicitly.

### `narration.json`
```json
{
  "kind": "tutorial",
  "use": "personal",
  "provider": "elevenlabs",
  "plan": "free",
  "voice": "<voice id>",
  "model": "eleven_v4",
  "approved": { "maxSeconds": 120, "minSceneSeconds": { "intro": 4, "add-receipt": 8 } },
  "lines": [
    { "id": "intro", "scene": "intro", "text": "Let's add your first receipt." },
    { "id": "tap-add", "scene": "add-receipt", "text": "Open Acme, then tap Add.", "say": "Open Ack-mee, then tap Add." },
    { "id": "choose-photo", "scene": "add-receipt", "text": "Choose a photo of your receipt.", "lead": 1.2 }
  ]
}
```
- `kind`: `promo` or `tutorial`, with no default. It sets the pace, pauses and music level below.
- `use`: `personal` or `commercial`, with no default. Commercial includes any promo or tutorial for a business, a paid
  or monetised product, or a client, even if the video itself earns nothing. If unsure, use `commercial`.
- `provider`: `elevenlabs`, `kokoro` or `file`. It is always explicit. An API key in the environment never
  selects ElevenLabs.
- `plan`: `free` or `paid`. Required for any ElevenLabs audio. It means the plan **when the audio was
  generated**, which for imported audio may not be the current plan. The user states it; the script doesn't
  look it up.
- `model` and `voice`: for Kokoro, `hexgrad/Kokoro-82M` and a voice name such as `af_heart`.
- `approved`: the approved maximum video length and a minimum length in **seconds** for every scene,
  including silent ones (the example is shortened). `fit` always starts from these values, so scenes can
  shrink again, and changing the BPM doesn't alter them. They change only when the user approves a new
  storyboard. Playback never reads them, and they aren't part of any audio hash.
- `lines`: any number per scene, in the order they're spoken. Scenes must also be in video order, and can be
  silent. `scene` must exist in `timeline.json`.
- `id`: required and unique. It uses lowercase letters, numbers and hyphens (`[a-z0-9][a-z0-9-]*`), so it is
  safe as a filename, and can't be `all` or a reserved Windows filename such as `con`. Changing a line's
  `id` makes it a new line, so ElevenLabs would generate it again.
- `say`: optional text sent to the voice instead of `text`, for pronunciation. `text` stays the readable
  version. Word timings use the words in `say` when it is set.
- `lead`: silence before the line, in seconds. It defaults to 0.3 and can't be negative. For a scene's first
  line, it's measured from the start of the scene. For later lines, it's measured from the end of the line
  before, so use it to leave time for an action on screen. If the end card has a logo animation, its first
  line must start after the animation finishes.
- For `file`: each line also has `file` (its path) and optionally `words` (`[{ "word", "start", "end" }]` in
  seconds from the start of the supplied file). The top level has `source`: `recording`, `elevenlabs` or
  `other`. `voice` and `model` aren't used. `elevenlabs` follows the same `use` and `plan` rules as the API.
  For `recording` and `other`, Claude asks once whether the user has the rights to use the audio.

### `src/voice.ts`
```ts
export type VoiceWord = { word: string; start: number; end: number }; // seconds from the start of the WAV
export type VoiceLine = { id: string; scene: string; src: string; lead: number; duration: number; words: VoiceWord[] };
export const VIDEO_KIND: "promo" | "tutorial" = "promo";
export const VOICE_LUFS = -14; // measured level of the processed voice
export const VOICE: VoiceLine[] = [];
```
A line's `duration` is its length in the processed WAV. `VOICE` is in spoken order. Line start frames are worked
out the same way in Python and TypeScript. Within a scene, add up each `lead` and `duration` in seconds, then
round each start once with `floor(x + 0.5)`, so rounding errors don't build up across a long scene.

Scene positions aren't stored here. They come from `timeline.ts`, so changing scene lengths can't leave
old positions behind.

## Commands

### `voice.py check`
Uses no network or credits, and changes no files. It validates `narration.json`, applies the usage rules, and lists
which lines are cached and which would be generated. It uses the same takes and source records that `make` would use
after recovery: it says which takes `make` will recover, and doesn't count their lines. For ElevenLabs, it prints the
number of characters to send, counted the same way as `make`. If an unclear request, an unfinished correction, a
damaged choice or another problem it can find would block requests, it says that `make` will stop before sending
anything. It doesn't check whether saved audio has changed or the API key works. It doesn't
convert characters to credits, because the pages disagree about the rate. It also estimates
speech length for the whole script and each scene, including leads and the final pause. It uses 3 words per
second for promos and 2.5 for tutorials, and flags scenes that look too long. Long scripts use more characters,
and every retake adds more, so it prints the total before the user approves a limit.

**Usage rules.** These stop the command and can't be overridden with a flag:
- ElevenLabs audio + `free` + `commercial` → refuse. Explain why, and list the options: Kokoro, a paid plan
  with newly generated audio, or the user's own recording.
- ElevenLabs audio without a stated `plan`, or any narration without `use` → refuse.

**Where the audio came from.** Before an ElevenLabs take or import enters the cache, `make` saves its raw
audio hash and plan in `voice.lock.json`, so a later failure can't leave cached audio without that record. Those entries are kept even if a take is no longer used. The same hash
can't later change from `free` to `paid`, or be relabelled as `recording` or `other`. Each take also saves its source
and plan. Processed ElevenLabs WAVs are recorded too, so they can't be imported as a recording. Their hashes and plans
are saved in `.voice/sources.json` and the lock file **before** the outputs are replaced.

**Combined records.** `make`, `check` and `verify` use the same code to combine the lock file, every take and
`.voice/sources.json`, never the current settings. **Free always wins.** Takes that aren't selected count too. If a
take is unfinished, only its Free labels count, because its audio can't be in use. If a record exists but can't be
read, they stop. Before checking imports or sending anything, `make` saves the combined records in the lock file in one step. A
paid take already recorded as Free can't be used as paid, but doesn't stop the run. So if the lock file is lost or
rolled back, Free audio stays Free while `.voice/` is still there.

**Damaged imports.** Each import first saves `import.json`, a small, synced marker with its source, plan and hash. If
its `meta.json` or `pending.json` is damaged but the marker is good, the label still counts. A take whose `meta.json`
is damaged is never used, and an unfinished one is never finished; the file is imported again for free. If the marker is missing or damaged, or the take came from
the API, the run stops and gives the full path. A damaged marker stops the run even if the rest of the take is fine.

**Other damage in `.voice/`:** the error gives the file's full path and a safe next step. Nothing damaged is ignored,
replaced or deleted. After recovery, `make` checks every line's current choice before it sends anything. A damaged
choice can be repaired, or the user can agree to move only that file out, which loses that choice.

If a `free` project has usable ElevenLabs API takes marked `paid` but none marked `free`, `make` stops before any request
and asks which is right, even if every line or the voice has changed, or `--redo` is used. If it has both, this is checked
for each line without Free audio, except `--redo` lines. Imports don't count. `make --correct-to-free` marks all the
project's ElevenLabs audio as Free, including damaged imports. It sends nothing and can't be undone. It updates both
sets of records first, then the choices, and relabels the takes and import markers last:
- **If there's a Free choice,** it stays. Paid takes that are still waiting, and any takes the paid choice replaced, are
  added to its `replaces` list, so they can't take over.
- **If there isn't,** the paid choice is copied, so a rejected take stays rejected. With no choice at all, a waiting
  take can still be used.

If it's interrupted, `.voice/correcting-to-free` makes `make`, `verify` and `master` stop. Close any locked file and run it again
with the same ElevenLabs settings, `plan: "free"` and `use: "personal"`. The result is the same as if it hadn't been
interrupted. Honest mistakes can still be corrected to a stricter label, such as from `paid` to `free`, or from
`recording` to ElevenLabs.

**Limits:** the script can't detect an incorrect first answer. Deleting both `.voice/` and `voice.lock.json`, using a new
project, editing the records or re-encoding the audio can also get around these checks. A fresh clone has no `.voice/`,
so losing only the lock file there has the same effect. Incomplete Free audio whose hash was never recorded can't be
recognised if it's moved out and imported under the wrong label. The guide says this clearly, and Claude must never use
any of these to get around the rule.

When ElevenLabs Free is allowed, every command prints: **include "elevenlabs.io" or "11.ai" in the published
title.** The delivery step repeats it and suggests a title. The script can't check where or how the video
is published.

### `voice.py make`
Runs `check`, generates any missing lines, then processes them and writes `src/voice.ts`.

- **Caching:** the key is a hash of the line `id`, provider, voice, model, voice settings sent, output format,
  spoken text and request version. The plan isn't in the key. Each take records its own plan, and only takes made
  on the project's current plan can be used. Voice settings aren't configurable in this version, so the voice's
  own settings are used. The request version changes only when the request itself changes, so changing how
  audio is processed never spends credits. Use is checked on every run and isn't part of the key. For imported
  files, the key also includes the file's contents and supplied words. Kokoro uses one key for the whole script.
- **Takes:** takes are numbered and never overwritten. `--redo <id>` adds and selects a new take, and
  `--take <id>=<n>` switches back without a request. For Kokoro, use `all` instead of an `id`.
- **Choices:** one is saved for each version of a line on each plan (or no plan). It's kept if a later step fails, if the
  text or plan changes and then changes back, or after `--correct-to-free` (see above). Every `--take` is checked before
  any is saved, and all are saved before any request.
- **One run at a time:** `make` and `--correct-to-free` hold an operating-system lock on `.voice/run.lock` from before
  their first check until they finish. A second run stops without sending or changing anything. A crash releases the
  lock. The file itself stays, and means nothing.
- **Credit limit:** ElevenLabs requests need `--max-chars N`, using a number the user approved after seeing
  `check`. If all missing lines and redos add up to more, `make` stops **before the first request**. If the
  user asked not to be interrupted, they set this limit upfront. If there's no limit, the script stops. The limit
  is for one run. A new request after an unclear one, such as a timeout, also needs the user's approval, and `make`
  enforces this (see "Unclear requests").
- **Safe writes:** before any request, `make` checks that `voice.lock.json` and `.voice/` can be read and written, that
  the run's longest paths work (including the choices and `sending.json`), and that the audio it will reuse hasn't
  changed. These checks never create a real take or request record. `voice.ts` and the WAVs are replaced only after every
  line succeeds. Each request, and any audio it returns, is saved in this order:
  1. While holding the run lock, write and sync `.voice/sending.json` with the line's id and key, the plan, the number
     of characters and the new take's number. It never includes the API key or the script. If this fails, or that
     take's folder already exists, send nothing.
  2. Send the request, then create that exact take folder, which is never shared.
  3. Add an `undelivered` marker, then `pending.json`, which includes the audio's hash.
  4. Write `raw.<ext>` directly, without renaming it, and make sure it's on the disk. It's never deleted after an error.
     This is still tried if step 3 fails.
  5. Record its source in the lock file, save it as the choice for its plan, write `meta.json`, then delete `pending.json`.
  6. Delete `sending.json`, then start the next request.
  7. After every output and `voice.lock.json` are updated, remove the markers for the takes used, and for any waiting
     takes the user replaced using `--take`.

  If step 5 is interrupted, the next run finishes it without a request. Otherwise, the take isn't recovered and
  `sending.json` stays. If the marker was saved but the audio or its details weren't, every run stops until someone
  checks that folder. If the folder or marker couldn't be saved, only runs that need new audio stop. Nothing is deleted.
  **Moving a take out and sending a new request are separate decisions, and each needs its own approval.** Every error
  about moving a take says that this could lose paid audio and the record of its plan, including that it was made on
  Free, and doesn't approve a new request. Imports use `import.json` instead of the marker, and
  have no request record. An unfinished or changed import is kept but never blocks a run, because importing again is
  free, unless it's damaged and has no good marker.
- **Folder syncs (POSIX):** syncing a file doesn't always save its entry in its folder. `sync_folder()` in `common.py`
  opens and syncs a folder on POSIX. **It does nothing on Windows, which has no such guarantee.** It never changes the
  save order above. Nothing here promises protection from power cuts, on any system.
  - **Every run:** `run_lock()` syncs the project folder, which holds the entry for `.voice`, before the run starts.
  - **Every safe write:** syncs the file's folder after the rename, then the folders that hold any new parent folders.
    It also syncs if the file hasn't changed, because an earlier run may have saved it but failed to sync.
  - **Before a request:** saving `sending.json` also syncs `.voice`. If that fails, nothing is sent. If the record was
    saved, it's deleted, but only if it's still exactly this request's record. Otherwise, the next run would wrongly
    say that it may have used credits.
  - **After a reply:** the new take's folder is synced after the marker and `pending.json` are saved, but before the
    raw audio. After the raw audio, its take folder and every folder above it, up to the project folder, are synced
    before any records are updated or `pending.json` is deleted. Recovery does this too. If one of these syncs fails,
    the audio, its details and `sending.json` are kept, nothing else is sent, and the next run can finish the take.
  - **After deleting** `pending.json`, `sending.json`, `undelivered` or `correcting-to-free`: syncs its folder. If this
    fails for `sending.json`, it has already been deleted. The warning or error says that a power cut could bring it
    back. This can't lead to another payment: the next run either deletes the record again or stops. Before the next
    request, its own record must be synced too.
  - **Left out**, because losing these can't lose a paid take or its records, or allow a second request: the test files
    that `make` writes and deletes, `run.lock`, deleting old WAVs, and the mastered MP4. The rename that tests
    `voice.lock.json` isn't synced on its own, because it saves the same records, and that folder is synced again when
    the records are combined.
  - **Limits:** a file system that can't sync folders stops `make`. Recovery checks the audio's hash and syncs its
    folders, but doesn't sync the audio file again. So if a crash comes before the audio file is synced, and there's a
    power cut soon after recovery, the audio could still be lost.
  - **This has only been tested on Windows with simulated POSIX folder calls.** It hasn't run on real POSIX, and nobody
    has tested it with a power cut.
  - After a power cut or crash during `make`, the request may have used credits, even if there's no `sending.json`.
    The user checks their ElevenLabs usage or history and approves any new request.
- **Files in use:** on Windows, another program that has a file open can block a rename for a moment. This includes our own
  `check`, `fit`, `verify` and `master`, which read `voice.lock.json` without the run lock. Every safe write, and the
  lock file check before requests, retries its rename only on Windows error 5 or 32. Each rename gets at most 5 tries,
  with waits that add up to 1.0 s. Then it stops with the original rename error, as any other error does straight away.
  It uses the same synced file each time, and never copies, deletes first or writes directly instead. A failed cleanup
  never hides the error. `raw.<ext>`, deletes and the finished MP4 don't use these retries.
  - Neither the retry nor its wait ever repeats a request.
  - After each wait, it rereads the file being replaced. If it's been created, deleted or changed since it was first
    read, or can't be read, the rename stops with its original error. Otherwise, a retry could overwrite something that
    was saved during the wait, such as a Free record.
  - Don't edit or restore these files while `make` or `--correct-to-free` is running. Two limits are accepted. First, a
    change can still be overwritten if it lands between the last check and the rename, or after the caller reads a file
    but before `write_atomic` does. Second, a blocked `pending.json` can keep new audio only in memory for up to about
    1 s longer, so if the run is killed then, that audio could be lost. `sending.json` would still block a new request.
- **Unclear requests:** besides step 6, `sending.json` is deleted only if no credits could have been used: after a
  complete 4xx reply other than 408 (including a final 429), a DNS failure or a refused connection. A 408 or any 5xx
  (such as 504 or 524) never counts, even if the reply is complete, because a server or gateway can send one after
  ElevenLabs has done the work and charged for it. The type of error decides this, never its message. A reply is
  complete only if all of it was read and its headers show where it ends. The record stays between 429 retries, and
  after a 408 or 5xx, a timeout, a dropped connection, a cut-off reply, a redirect, an unusable 200 reply, a failed
  save, a crash or anything uncertain. This is also true when one of these follows a 429.
  - After recovery, the next run deletes the record if its exact take (same id, key, number and plan) is complete and
    its audio matches its hash. The take may have changed from paid to Free since then, but never from Free to paid.
  - Otherwise, a run that needs new audio stops **before the `--max-chars` check**. A damaged record does the same. Runs
    that only reuse takes, use `--take`, import files or correct to Free still work and keep the record. An incomplete
    API take (above) still stops every run.
  - The error gives the full path. The user can check their ElevenLabs usage or history. Only after they approve a new
    request should that one file be moved out of the project. Claude never moves or deletes it on its own, and no flag
    skips this.
  - If the record can't be deleted, it stays, and that's shown along with the normal result or error. If its take was
    saved, the next run or request replaces or deletes it.
  - The record stops a second payment without approval. It can't recover audio that never arrived, or tell whether
    credits were used.
- **Retries:** plain `make` uses a waiting (`undelivered`) take unless the user chose another with `--take`. `--redo` on a
  line with a waiting take for the same text, voice and plan stops before any request, and says to run plain `make`. If
  anything fails after audio arrives, the error gives the original problem and lists the new takes, which need no new
  requests. It says to run plain `make` **without `--redo`** only if that would help. It doesn't say that if a request is
  unclear, audio couldn't be saved, or a take can't be used. A take whose audio doesn't match its hash is kept but never
  used, and doesn't block `--redo`.
- **Unusable takes:** if a take can't be decoded or trimmed (for example, it's silent), the error gives its line and
  number, and says that nothing was deleted. It suggests an older take with different, undamaged audio, if there is one,
  using `--take`. For an import, it also says to replace the file. Otherwise, Claude asks the user before changing the
  script or sending anything. `--redo` stays blocked while that take is waiting.
- **ElevenLabs:** one request per line, using only the standard library. Requests run one at a time. On
  `eleven_multilingual_v2`, `previous_text` and `next_text` help the lines flow together. They aren't sent with
  other models, including v4, because support isn't confirmed. They aren't part of the cache key, so editing one line doesn't regenerate its neighbours. It requests `mp3_44100_128`, and
  ffmpeg converts it to WAV.
  - The key is `ELEVENLABS_API_KEY`. `voice.py` uses the first non-empty value from: the environment, then `.env`
    in the folder that contains `SKILL.md` (the skill's `.env`). It never uses a key from the project. The script
    uses only that variable. It never loads the file's other values, and never runs the file as code.
  - **Never put the key in a project's `.env`, `.env.local` or any other `.env*` file, even if Git ignores it.** Remotion
    loads the project's `.env` (or `.env.local` if there's no `.env`) and gives every value to the pages it renders.
    Studio also writes those values into its page, and listens on all network interfaces. The Remotion command line
    also runs `dotenv.config()`, so choosing a different Remotion env file isn't a full fix.
    - If Studio or a render has run with the key in the project, the user must create a new key, revoke the old
      one, and put the new key in the skill's `.env`. If neither has run, they move the key there.
    - `find_key()` first checks the project's `.env` and `.env.local`, even if the key is set elsewhere. `verify` does
      this check before anything else, which also stops `master`. If either file has a non-empty
      `ELEVENLABS_API_KEY`, or exists but can't be read, the command stops. The error names the file but never shows
      the value. `make` sends nothing. Blank values, comments and similar names are fine.
    - The check follows how Remotion's dotenv (17.3.1) finds values, and **doesn't go line by line**. It searches the whole
      file for `ELEVENLABS_API_KEY` at the start of a line, after optional whitespace and `export`, then for `=` or `:`,
      which can be on a later line. A quoted value can come after blank lines. After a colon, an unquoted value can be on
      the next line, so another setting directly after a blank `ELEVENLABS_API_KEY:` also counts as its value and stops
      the command. It uses JavaScript's list of whitespace, which includes extra byte order marks. Every kind of line
      ending gives the same result. It reads as UTF-8, with or without a byte order mark, and replaces bytes it can't
      read. Very long gaps must not make it slow. It only finds out whether a value could be loaded. It never keeps, logs
      or returns that value.
    - **It can't find the key under another name.** `check`, `fit` and a `make` that needs no key don't run this
      check, so their success doesn't mean that the project is safe to use with Remotion.
    - The project can't be the skill folder. `find_key()` and `verify` compare the real folders before opening any
      file, and stop if they're the same or can't be compared.
    - **These checks can't stop someone running Remotion directly, and `verify` may run too late.** Explain
      this before anyone starts Studio or renders. Always run Remotion from the project, never the skill folder.
      Never give a variable that holds this key a name starting with `REMOTION_`, because Remotion shares those too.
    - Tests must never use a real project or the real skill folder. They use temporary folders and fake keys.
  - The user types the key into the skill's `.env` in their own editor, so no restart is needed. It must never go in
    chat, a `!` command or any project file. Claude never opens or prints any `.env*` file. Only the narration code
    may read the skill's `.env` and the project's `.env` and `.env.local`, and it looks only for this name. Scripts
    report only whether a key was found and where, or which project file must be fixed.
  - Before using a key from the skill's `.env` inside a Git repo, `voice.py` checks that Git ignores the file and
    doesn't track it, and stops if not. Both this repo and the project template still ignore `.env` and `.env.*`.
    Release packages and updates to the installed skill must never include `.env` or overwrite one that's already there.
  - The key is sent only as the `xi-api-key` header to
    `api.elevenlabs.io`. It is never printed, saved or taken as an argument, and redirects are refused.
  - The intake guide recommends a key limited to the access it needs, with a credit limit if the account offers one.
  - Rate-limit and busy errors (429) are retried up to 3 times with increasing waits. Timeouts, dropped
    connections, 408 and 5xx replies **aren't** retried automatically, because the request may already have used credits.
    A 429 is retried only if its whole reply was definitely read. If an error reply is cut off, or can't be shown to be
    complete, the command stops, shows the HTTP status, and says the request may have used credits.
  - Other errors stop the command and show the HTTP status, `detail.code` and message. The parser handles
    `detail` as an object or a list. Missing keys, insufficient credits and blocked voices also get a
    suggested fix. **It never switches provider, voice or model by itself.**
- **Kokoro:** runs `voice_kokoro.py` with the Python from its own environment, so PyTorch isn't installed
  in the user's main Python. The environment is in `~/.cache/app-promo-motion/kokoro`, or the folder set in
  `APP_PROMO_KOKORO_HOME`. Both must be outside the skill and project, so updating the skill doesn't delete
  it. Setup steps go in `audio.md`, and nothing is installed without asking.
  - The whole script is generated together to avoid very short inputs. The script tracks which tokens belong
    to which line, adds each result's audio offset to its times, and cuts in the quietest part of the gap
    between lines. If it can't find a reliable gap, it stops instead of cutting through a word.
  - The pronunciation fallback stays on, and the script records **every word that uses it**. `make` lists
    them, and the user must check them at the voice checkpoint. Use `say` to fix any that sound wrong. If the
    fallback doesn't load, `make` stops. It also stops on any spoken word whose phonemes are `None` **or an
    empty string**, because Kokoro changes one to the other.
  - Any change remakes the whole script, which costs nothing.
- **File:** copies the user's audio into the cache and never changes the original. It supports one file
  per line. Without `words`, the line can be fitted and mixed, but visuals can't be matched to its words.
- **Words:** for ElevenLabs, characters from `alignment` are grouped by whitespace. `normalized_alignment`
  is never used, because its text can differ from the script. If `alignment` is null, or its characters don't
  match the sent text, `words` is empty and a warning is printed. For Kokoro, tokens are joined using
  their whitespace. Any word without a full start and end time gets the same treatment: `words` is empty
  for that line, with a warning. Times are never guessed. The one exception is that Gate A's v4 times ran 0.04 s
  past the audio. Before trimming, an end time up to 0.1 s past the raw audio is moved back to the audio's
  end. If it's further past, or the word starts at or after the audio's end, the line's `words` is empty, with a
  warning. This rule applies to **every** word, including supplied ones. After these checks on the untrimmed audio,
  trimming moves the times and limits them to the trimmed clip: an early start becomes 0, and a late end becomes the
  clip's end. If any word then starts at or after the clip's end, or its end falls before its start, the line gets no
  word times, with a warning.
- **Processing:** extra silence is trimmed from each end, keeping 50 ms, and word times are shifted to
  match, as described above. Files become 48 kHz WAVs. **One gain is applied to all lines**, calculated from all of them joined
  together, so quiet and loud lines keep their natural differences. A true-peak **limiter** then holds peaks
  at −1.5 dBTP. The voice is raised towards −14 LUFS, but the gain is reduced if the limiter would lower any
  peak by more than 6 dB. Lowering the whole voice just to control its peaks isn't allowed. If its peaks are
  too high for that, `make` stops and asks for a cleaner recording. The joined
  result is measured again and saved as `VOICE_LUFS`. Below −18 LUFS, `make` warns that the voice is too quiet.
  To save memory, true peaks and limiting are worked out in overlapping 3-second blocks, with the same results. Memory
  use still grows with length: in a test, levelling 5 minutes of generated audio used about 240 MB extra.
- **Lock file:** audio source records are saved straight away, as described above. `make` updates the rest of
  `voice.lock.json` last, using a temporary file so a crash can't damage it. The finished file contains hashes of the audio settings and lines, any
  supplied source files, `voice.ts` and every output WAV, as well as the selected takes and the audio sources.

### `voice.py fit`
Suggests scene lengths and changes nothing. Claude updates `timeline.json`, which keeps creative decisions
out of the script.

- A scene with narration needs the total `lead + duration` of **all its lines**, plus a pause at the end: 0.3 s
  for promos, or 0.8 s for tutorials so the result stays visible. This is rounded up to a whole beat. It never gets shorter
  than its `approved.minSceneSeconds`, so reading time and logo animations are kept. It doesn't use the
  current `timeline.json` lengths as minimums. If any scene has no approved minimum, it stops.
- It uses `BEAT_FRAMES` with a custom track and BPM otherwise, with the same rounding as `timeline.ts`
  (`floor(x + 0.5)`; Python's `round()` gives a different frame in some cases).
  Scenes are fitted in order, because real beats aren't evenly spaced. If it runs out of detected beats, it
  stops and says to rerun `beats.py` with more `--seconds`. It also stops if `music` is `custom` and
  `BEAT_FRAMES` is empty or doesn't include the final beat, instead of falling back to an even BPM grid.
- **No music:** `"music": "none"` in `timeline.json` uses an even BPM grid for scene timing. `BEAT_FRAMES` must be
  empty. The generated-music rule below doesn't apply, and no track is needed.
- **Custom music:** the track must cover the whole video. If the file is missing or too short, `fit` stops. The user can choose a
  longer track, generated music or none. It isn't looped automatically. When switching away from a custom
  track, set `music`, reset `beats.ts` to its empty template, and choose the BPM again.
- **Generated music:** (end-card start − second scene's start) must be a multiple of 4 beats and at least 8.
  If it isn't, `fit` adds the fewest beats needed to the last feature scene and says so. If the project
  overrides `groove_start` or `groove_end`, the rule uses those values. `fit` also lists every non-empty
  music override, including `crash_beats`, `fill_beats`, `open_hat_beats`, `swell_beats` and `kick_gap_beats`.
  These are fixed beat positions, so Claude must move or confirm each one when scenes change. `compose.py`
  still has the final say.
- It prints old and new lengths and the total. If the total is over `approved.maxSeconds`, Claude shortens
  the script instead of speeding up the voice. That means making those lines again and getting them approved.

### `voice.py verify`
Checks the final `timeline.json`, `voice.ts` and WAVs. It writes, creates and changes nothing, and doesn't use the run
lock. It exits with an error if:
- `--correct-to-free` hasn't finished;
- `voice.lock.json` is missing, or any hash in it doesn't match (it doesn't need `.voice/`, so it works in
  a fresh clone, as long as any supplied source files are there);
- a record in `.voice/` exists but can't be read. An unfinished take doesn't fail the check by itself;
- a supplied file, or the ElevenLabs audio used, doesn't match the combined records. ElevenLabs audio must also be in
  the lock file, so the project passes in a fresh clone;
- a processed WAV that the project uses is recorded as Free, and the project is paid or commercial;
- `music` is `custom` and the detected beats don't reach the final beat;
- a scene is shorter than its approved minimum, or the video is longer than its approved maximum;
- a WAV is missing, or its length doesn't match `voice.ts`;
- `music` is `custom` or `generated` but `music.wav` is missing or ends before the video does, or `music` is
  `none` but `BEAT_FRAMES` isn't empty;
- generated music doesn't match its record. `compose.py` saves `music.json` with the music's hash and the BPM,
  style, scenes and music overrides it used. This also catches a custom track left over from before;
- a line or its final pause doesn't fit inside its scene, two lines overlap, or a line runs past the end of the video;
- word times are out of order or outside their WAV;
- the usage rules fail.

It warns if a line has no word times, or is spoken faster than 3 words per second in a promo or 2.5 in a
tutorial. One fast line doesn't fail the check.

### `voice.py master <in.mp4> <out.mp4>`
Voice, music and effects change the final level, so the rendered audio is mastered after mixing. It runs the
usage rules and `verify` first, so it makes all the same source checks and saves nothing if one fails. It then refuses a render of the wrong length, or one older than `timeline.json` or
any file in `src/` or `public/`. This catches most old renders, but not all of them, so always render again after a
change. Next, it checks the unmastered mix. If that mix peaks at 0 dBFS or higher, the
audio may already be clipped, which mastering can't fix. It stops and says to lower the mix or effects.

1. Measure the mix and calculate the **fixed** gain needed to reach −14 LUFS.
2. Apply the gain, then a true-peak limiter: `aresample=192000,alimiter=limit=0.79:level=disabled:latency=1,aresample=48000`.
   Without `latency=1`, this limiter delayed the test audio by 5 ms.
3. Encode as 48 kHz, 320k AAC, copy the video unchanged, and add `+faststart`. Use a temporary file.
4. Measure the encoded MP4. If needed, adjust the gain or lower the limiter, and try again from the
   **original mix**, up to 4 times in total.
5. Save the final file only if it's between −14.5 and −13.5 LUFS with a true peak of −1 dB or lower.
   Otherwise, show the measurements and fail. It never overwrites an existing file.

It doesn't use `loudnorm`. Even with `linear=true`, it switches to dynamic mode when a fixed gain would go
over the peak limit, which can change how far the music drops. On the review's simulated mix (−15.6 LUFS,
−1.3 dB peak), it peaked at −0.5 dB and changed the audio to 96 kHz at about 134 kb/s. The method above gave
−14.2 LUFS, a −2.0 dB peak, 48 kHz and about 334 kb/s. A copy 2 dB quieter gave the same result. Both tests
used Windows speech, not a full Remotion render, so the full test must confirm the result. Projects without
narration don't need this step. The manual mastering advice in `audio.md` has the same problem, so it is
corrected too.

## Playback

`Promo.tsx` adds one `<Audio>` per `VOICE` line inside a `Sequence`, starting at its scene's first frame plus the
line's start frame, worked out as above. Each `Sequence` is long enough for the whole line. If `music` is
`none`, it doesn't add or load the music file. Otherwise, music still plays as it does today, at the volume
set below. The Remotion composition is still called `Promo`, even for tutorials, so existing commands work.

`lib/narration.ts` provides:
- `musicGain(frame)`: multiplied by the existing fade-out. With no voice lines, it is always exactly 1, so
  the current mix doesn't change, whatever `VIDEO_KIND` says. With narration, it assumes the music is at −14 LUFS
  and uses the measured voice level. **Tutorials** use `10^((VOICE_LUFS + 14 − 20) / 20)` for the whole video, so
  the music stays 20 dB below the voice and never rises between instructions. **Promos** work like this:
  - **under speech:** `10^((VOICE_LUFS + 14 − 13) / 20)`, which puts the music 13 dB below the voice, the
    middle of the existing 12–14 dB rule;
  - **everywhere else:** `min(1, 10^((VOICE_LUFS + 14) / 20))`, so the music is never louder than the
    voice. Without this, a quiet voice would be followed by a sudden jump in the music;
  - it fades over 6 frames before and after each line. If lines are less than 1 second apart, the music stays
    low between them so it doesn't pump up and down.
- `wordFrame(id, n)`: the frame, counted from the scene's start, when word `n` begins. It throws a clear
  error if that word has no timing, so visuals never use a made-up time. Visuals start 1–2 frames before
  their word, as `audio.md` already says.

Sound effects aren't lowered automatically. The guide says to put them between lines when possible, and to lower any that fall under speech.

## Workflow changes

1. **Intake:** ask whether it's a promo or a tutorial, how long it can be, and whether they want narration.
   Tutorials always have it. With narration, ask what the video is for, then settle the voice source and
   ElevenLabs plan. For tutorials, also ask what the viewer should be able to do by the end, and offer no music
   (the default) or quiet music. If using ElevenLabs, explain that the script text is sent to them. Never put
   personal or customer data in it.
2. **Storyboard (checkpoint 1):** add a narration column, approved with the storyboard. Tutorials follow the
   rules in the next section. For promos, the current writing rules still apply, but lines in longer explainers
   can share a scene: one clause per **line**, at most about 3 words per second, with the main claim in the
   first 10 seconds. Narration and headlines make the same point in different words. The video must still
   make sense on mute.
3. **Voice (new checkpoint 2):** **scaffold the project first**, because scaffolding replaces `timeline.json`
   and `src/beats.ts`. With no music, set `"music": "none"`. For a custom track, then run `beats.py`. Add the storyboard's scenes by changing only
   `scenes`, so the detected `bpm` and `music` are kept. Then:
   1. Write `narration.json`, including the approved lengths, and run `check`.
   2. For ElevenLabs, get the user's approval for the character limit, then run `make`. Other sources go
      straight to `make`.
   3. Give the user the WAV paths and any words to check. Claude can't judge how a voice sounds, so it must
      not claim the voice sounds good.
   4. After approval, run `fit`, update `timeline.json` and any music overrides, then run `verify`.
4. **Build, stills (now checkpoint 3), music and effects:** as now, using the new timing. After fitting, use
   `compose.py` for generated music. For a custom track or no music, use **only** `compose.py --sfx-only`.
   The normal command can replace the user's track, or make music the video won't use. If it needs more beats, rerun `beats.py`, then `fit`, update
   the timeline, and run `verify`.
5. **Render and QC:** run `verify` before rendering and `master` after it. Run the existing checks on the
   mastered file.
6. **Deliver:** name the voice and source. For ElevenLabs Free, include the required title credit and
   say that the video is for personal, non-commercial use only. Also say that its narration must be replaced
  before any commercial use, even after upgrading. Say what hasn't been listened to.

If the user asked not to be interrupted, the voice checkpoint is skipped like the others. The final report
must say clearly that **no one has listened to the voice yet**, and list any words whose pronunciation
needs checking. This doesn't override the usage rules.
Projects without narration keep the current two checkpoints.

### Tutorials

`references/tutorial.md` covers these rules, which replace the promo rules wherever they conflict:
- **Plan:** a short introduction with the goal, then one scene per step, then a recap. Cover one task per video.
  Split a tutorial that covers several tasks, instead of rushing through them.
- **Accuracy:** do every step in the real app before writing the script, and use the labels shown on screen.
  Include anything the viewer needs first, such as an account or permission. Never skip a required step or
  show a result the app doesn't produce. Recheck the steps if the app has changed since they were captured.
- **Narration:** one action per sentence, in order. Say where it is, then what to do: "At the bottom, tap Add."
  Aim for at most 2.5 words per second, with a pause when the viewer needs time to see something.
- **Picture:** keep the whole action and its result visible, at a speed the viewer can follow. Show the tap or
  click as the narrator names it. Long waits can be cut or sped up only if that's clear on screen. Use slow
  zooms to make controls readable. Don't cover the control being explained, and keep the layout consistent.
- **On mute:** each step has a short title, such as "2. Tap Add", so it can be followed without sound. Full
  captions are still out of scope.
- **What doesn't apply:** the promo hook, 20–30 second length, proof moment in every scene, fast cuts, and
  rules that force a different layout or recipe in each scene. Tutorials also don't need a marketing CTA. The
  real-UI, privacy, honesty, readability, safe-area and device rules still apply. So does ending on the
  brand's logo animation, if it has one.
- **Checks:** planned reading or listening pauses can be longer than 3 seconds, and can make `motion_check.py`
  report `FROZEN` or "slideshow-ish". Look at each warning and explain it, but don't add movement just to
  remove it. The "fresh eyes" reviewer gets the script and frames, lists the steps, and flags anything missing,
  unclear or shown in a different order. They can't hear the audio, so the user still checks the voice.
- **Long videos:** approve stills and the voice before the full render, and preview risky sections with
  `--frames=<start>-<end>`. Before the full render, time a short section and tell the user the estimated
  render time. Use `--concurrency=2`. Splitting a render into parts is out of scope.

### Documents to update
- `SKILL.md`: description, length and checkpoint wording, workflow, usage and credit rules, reference map.
  Include narrated app and website tutorials, remove their exclusion, and send them to `tutorial.md`. Keep
  promo defaults at 20–30 seconds, allow longer videos on request, and say which promo rules tutorials skip.
- `references/audio.md`: replace the optional voice-over section with the new process, setup steps and
  fixes for common errors. Correct the manual mastering advice. Keep its writing,
  word-matching and sound-effect rules, and its ban on shipping the computer's built-in text-to-speech.
- `references/intake.md`, `references/motion.md` (timing and longer videos), `references/qc.md` (including tutorial checks), `references/pitfalls.md`
  (Kokoro on Windows), `README.md` (features, requirements, licence limits) and
  `assets/template/gitignore.txt` (`.voice`, `.env` and `.env.*`). The template also gets a `.gitattributes` file, so
  Git on Windows doesn't change the line endings in `voice.ts`. Older projects need it before they add narration.

## Gates: prove the unknowns first

Do these before building the parts that depend on them. They are small throwaway tests, run outside the repo.
Record the results in this spec.

**Gate A: ElevenLabs Free.** Needs the user's account, an API key and a voice they made with Voice Design
on the website and saved. Creating one uses credits for its preview text. The user runs the website steps and
sets the key themselves. One request of about 60 characters passes if it returns playable audio and usable
timings with `eleven_multilingual_v2` and `mp3_44100_128`. If that works, try `eleven_v4` once. Use v4 only if
it also returns timings and the user prefers its sound.
- If the format is refused, try another documented format with no stated plan limit.
- If saved voices don't work on Free, the API option remains for accounts that can use it. The user chooses
  between Kokoro and ElevenLabs website audio (if their account lets them download it). The skill doesn't
  look for ways around plan limits, such as using old voice IDs.

**Gate A result (2026-12-01): passed. The user listened and chose v4.** They also confirmed that the account is
on Free and the voice was made with Voice Design.
One request per model used the user's saved voice, the same 60-character line (11 words) and
`mp3_44100_128`. Both returned HTTP 200, playable 44.1 kHz mono audio at 128 kb/s, and an `alignment` that
matched the text exactly.

| | `eleven_multilingual_v2` | `eleven_v4` |
|---|---|---|
| Reported `character-cost` | 48 | 48 |
| Audio length | 3.34 s (3.3 words per second) | 4.44 s (2.5 words per second) |
| Level and peak | −19.6 LUFS, −5.1 dB | −19.9 LUFS, −5.0 dB |
| Last word ends | 3.30 s | 4.48 s, 0.04 s **after** the audio ends |

- In this sample, v4 word times were all multiples of 0.04 s, so they may be less precise than v2's.
- The test didn't compare times with the waveform, and didn't test `previous_text` or `next_text`. Before visuals
  rely on v4 word times, compare at least 10 clear word starts in a real script with its waveform. If any are
  more than 100 ms out, use whole-line timing with v4.
- **Later result (2026-12-01): use whole-line timing (`lineFrame`) for v4.** A real narrated tutorial made with v4
  checked its word times against clear sound starts after pauses. Of 26 starts, 24 were within 100 ms. The worst two
  were 130 and 150 ms out, possibly because of breaths. The starts were detected automatically, and nobody has
  compared them by ear. In the same run, the processed and mastered video was 70.5 s long, with no music. All 10 lines
  started within 0.3 ms of their planned positions after mastering, at −14.0 LUFS with a −4.2 dB peak. Its AAC audio
  was 197 kb/s by `ffprobe` (see the bitrate result below).
- It tested one short line, not a long tutorial. The user still approves each project's voice.
- The reported cost was lower than the number of characters sent. `--max-chars` still limits characters
  sent, not credits. This one test doesn't establish the credit rate.

**Gate B: Kokoro.** First, check the licences of its required tools on their official pages, record them, and
tell the user, including about the GPLv3 components. Then ask before downloading anything, because PyTorch
and the model are large. In a separate environment,
generate six short promo lines, including an invented product name. It passes if:
- it installs on Python 3.10.2 and Windows 10, and makes 30 seconds of speech in under 2 minutes after the
  first run;
- the lines can be split without cutting into words;
- the start times of at least 10 clear words are within 100 ms of those measured by hand on a waveform;
- with the real package, the invented name is listed as using the fallback, and words with `None` or empty
  phonemes stop the script, as does a fallback that doesn't load;
- the user listens and accepts the quality.

If only word-time accuracy fails, but lines still split cleanly, Kokoro can be used without word timings.
If anything else fails, stop and bring the user the results and options.

The gates are independent. Shared code and the `file` source don't depend on either, so they can be built
first. An AI voice option is documented as supported only after its gate passes.

## Testing

- **Unit tests** (`tests/test_voice.py`, standard-library `unittest`) use no internet, credits or Kokoro:
  - usage rules for every provider, source, plan and use combination, including imported ElevenLabs audio;
  - `kind` and `id`: missing, duplicate, invalid and reserved values, and lines out of scene order;
  - several lines in one scene: start frames, rounding in a long scene, different leads, both types of final
    pause, and two lines with the same text. Also test redoing one line and changing an `id`;
  - the same imported audio changing from Free to paid, or from ElevenLabs to another source (both refused);
  - cache reuse, a changed plan, voice or line, imported file changes, and a
    failure partway through, which must still record each saved take's source and plan. Changing only the processing must make no requests;
  - redoing a line, keeping the old take and switching back without a request;
  - `--max-chars`, including redos, with **no requests** when it's missing or too low;
  - UTF-8 text, including curly quotes, accents and an em dash;
  - word grouping, punctuation, null or mismatched timings, and times shifted by trimming, and end times
    just over, exactly at and well past the 0.1 s limit;
  - Kokoro's offsets across several results, line boundaries, missing times and unknown words, using saved data;
  - fitting short videos and a 10-minute timeline by BPM and uneven detected beats, no music, missing or short
    music files, empty or too few custom beats, the 4-beat rule, music
    overrides and silent scenes. At 96 BPM, beat 6 must be frame 113. After a line gets shorter, its scene
    must shrink too, but never below its approved minimum;
  - every `master` stop condition, including a clipped mix, a failed final check and an existing output file;
  - every `verify` failure, including a missing lock file and a different WAV of the same length. A fresh
    clone without `.voice/` must pass if any supplied source files are there. Test this with a real clone and
    `core.autocrlf=true`;
  - losing nothing after a failure: no requests with a damaged or locked lock file, audio kept if saving its record
    fails, and the right take used after a failed retake. Also test correcting paid to Free, a lost lock file,
    importing processed Free audio, and cutting error messages without showing part of the key;
  - folder syncs, with simulated POSIX folder calls: the order before and after each request, every folder sync after a
    reply failing in turn, recovery, a failed sync of `sending.json` before a request, records changed by someone else,
    and deletes. Windows must never sync folders. Also test that moving a take and sending a new request need separate
    approvals;
  - two real processes at once, a first request and a retake each killed while waiting (repeating either must send
    nothing), a failure at each step of saving a take, every clear and unclear reply, and a request record that's damaged or
    can't be written or deleted. Also test following the advice after a locked output file;
  - an interruption at each step of `--correct-to-free`, with every kind of choice and damaged imports. After a finished
    or interrupted correction, restoring the old lock file and settings must fail `verify` and `master`. Also test a
    lost or older lock file with raw and processed Free audio, unusable takes, and damaged choices, takes and markers;
  - `check` counts the same characters as `make`, and neither it nor `verify` changes any file;
  - tests that really catch problems: break important features one at a time, and check that a test fails each time;
  - ElevenLabs requests and errors against a fake server: request format, both `detail` formats, 429 retries,
    no retry after a timeout, refused redirects, and no key in any output or saved file;
  - finding the key: the environment before the skill's `.env`, a blank value, quotes, spaces and Windows line endings.
    It must stop if Git tracks the skill's `.env` or doesn't ignore it, and must never run anything in the file;
  - a key in the project's `.env` or `.env.local`, in every form that dotenv loads, including values and `=` on later lines,
    unusual whitespace, extra byte order marks and every kind of line ending. With a 2,000-space gap before the key, the
    check must still stop within 10 seconds in a separate process. Even with another key in the environment, a project key
    must stop `find_key()`, `make` (before anything is sent), `verify` and `master`, without showing or saving the key. A file
    that can't be read, and a project that's really the skill folder, must also stop. Blank values, comments and similar
    names must not. Both folders are always temporary, and every key is fake;
- **Template:** `pnpm typecheck` passes with both empty and filled `voice.ts` files.
  `node --test tests/narration.test.mjs` tests `narration-math.ts` directly. This needs a Node version that
  can run TypeScript files without a build step (the laptop has 24.19). Only people developing the skill need
  it; users still need Node 18+. With no lines, the gain is exactly 1 on every frame, for both values of
  `VIDEO_KIND`. Tutorial music stays at one level between lines. Line start frames match the Python results for
  the same shared test cases, including long scenes. Other checks cover loud
  and quiet voices, fades, nearby lines, and the first and last frames.
- **Full test:** make a short scratch project using **real speech**, not a steady tone, because speech has
  much higher peaks compared with its average level. For tests only, speech from Windows or a Gate B sample
  is fine, imported with the `file` source. Include sound effects and at least one gap of 2 seconds or more
  between lines. Run every command, render once at `--concurrency=2`, then master it. Also test `master` on
  a mix that needs to be louder.
  - Check line positions, and compare the voice and music as separate tracks, both **under speech and
    between lines**. Overall loudness can't show this. Between lines, compare the music with the
    level of the spoken sections joined together, because the voice track is silent there, and leave out the fades. Music should be 12–14 dB below the voice under
    speech, and no louder than the voice elsewhere. Allow 1 dB, because music varies.
  - Check that the unmastered mix isn't clipped. In the final MP4, check loudness, peak, 48 kHz audio, an AAC
    bitrate near 320k, and that the video stream is unchanged.
  - Render a project without narration before and after the change, and confirm that its decoded audio
    is identical.
- **Long tutorial test:** make a tutorial of at least 90 seconds with real speech and several lines in a step.
  Run every command, then render it at half size with `--concurrency=2` and master it. First use no music, with
  no `music.wav` in the project, and check that the first and last lines play at the right times. Then
  test quiet generated music by rendering **only the audio**, and check that it's 20 dB below the voice (within
  2 dB, because music varies) under speech and between lines. Record both render times. Before the full
  render, estimate its time and ask the user, because it could use the laptop for a while.
- **Real voices:** use the gate samples. Automated tests never call ElevenLabs.

An Opus subagent reviews the implementation, read-only, before it is reported as done.

### Full test results (Task 12, Steps 1–3, 2026-12-02)
These used Windows speech, imported with the `file` source and `"source": "other"`, in new scratch projects with plain
coloured scenes and Arial. They didn't use ElevenLabs. They ran on Windows only, with Remotion 4.0.532, Node 24.19.0,
Chrome 158 (`--chrome-mode=chrome-for-testing`) and `--concurrency=2`.

- **Promo (Step 1):** 20 s at 1080×1920, generated music (`minimal`), three lines in three scenes, the template's sound
  effects, and a 4.1 s gap between two lines.
  - Every line started within 0.06 frames of its place in `LINES`, measured in a voice-only WAV.
  - Under speech, the music was 12.5 dB below the voice (target 12–14 dB). In the gap, it was −14.6 LUFS, against
    −14.9 LUFS for the spoken voice, so no louder than the voice.
  - The unmastered mix peaked at −1.8 dB. After `master`, it was −14.1 LUFS with a −2.0 dB true peak, 48 kHz stereo AAC
    at 308 kb/s. The video stream's MD5 didn't change.
  - Render times: the video took 73 s, and each audio-only WAV took 15–16 s. Free memory stayed above 2.9 GB.
- **A quieter mix (Step 2):** a copy 4 dB quieter (−19.2 LUFS) was mastered to −14.1 LUFS with a −2.0 dB true peak, at
  308 kb/s, and its video stream was unchanged.
- **Tutorial (Step 3):** 92 s with seven scenes (an introduction, five steps and a recap), 13 lines, and two or three
  lines in four scenes. Its approved scene minimums were raised so it would be over 90 s. Windows speech is faster than
  the tutorial pace, so `verify` warned about 9 fast lines.
  - **No music, and no `music.wav`:** a 5 s preview at half scale took 23 s. The full render at half scale
    (540×960) took 202 s. After `master`, the first and last lines started exactly on their planned frames. The file
    was −14.0 LUFS with a −3.0 dB true peak, and its video stream was unchanged.
  - **Quiet generated music (`calm`):** the voice-only and music-only WAVs took 54 s and 52 s. Under speech, the music
    was 20.4 dB below the voice (target 20 ± 2 dB). Across all six gaps of 2 s or more, it was also 20.4 dB below. Gap
    by gap, three were outside 18–22 dB (17.9, 22.1 and 22.3 dB), because the generated track's own level in those
    gaps ranged from −11.7 to −16.0 LUFS. The gain applied to the music was the same −21.72 dB in every section.
    That's the expected −21.5 dB after Remotion 4.0.532's volume rounding: a volume curve is rounded to steps of
    1/97, then to three decimal places, so −21.5 dB becomes 0.082 (−21.72 dB). **Decision:** the check is now the
    gain in every section (within 0.7 dB, after rounding) plus the level under speech and across all gaps together
    (20 ± 2 dB). Single gaps are reported, not failed. This run passes both.
- **Bitrate (decided):** the speech-only tutorial was mastered at 97 kb/s, the real one above at 197 kb/s, and mixes
  with music at 308 kb/s. With ffmpeg's built-in AAC encoder, `-b:a 320k` is a target: simple audio uses fewer bits
  because it needs fewer (in a test with the same setting, silence used 2 kb/s, this speech 102, noise 242 and the
  promo's mix 312). A fixed rate would only add padding, so the encoder setting is unchanged. The check is now: AAC,
  48 kHz, made by `voice.py master`, and no more than about 330 kb/s. Lower rates for speech are fine. Nobody has
  compared the quality by ear.

## Release

Build on a feature branch. Commits, pushes, updating the installed skill in `~/.claude/skills` and releasing
a new version each need the user's approval. The installed copy must be updated from this repo, not edited
separately, so the two don't drift apart again. Before any release, check that the package has no `.env`.

## Done when

- A personal promo or app tutorial can go from an approved script to a mastered, narrated video with the user's
  ElevenLabs Free voice and v4. Videos over 30 seconds, several lines per scene and no music all work.
- ElevenLabs Free audio is refused when the project is marked commercial, including after a plan change.
- Each voice source that passes its checks works with the same fitting, playback and verification steps.
- Projects without narration behave as before.
- All tests pass, and the user has listened to and approved a real sample.

## Sources

- ElevenLabs: [pricing](https://elevenlabs.io/pricing),
  [API pricing](https://elevenlabs.io/pricing/api),
  [Free plan](https://elevenlabs.io/text-to-speech),
  [publishing and credit rules](https://elevenlabs.io/docs/help-center/legal/can-i-publish-the-content-i-generate-on-the-platform.md),
  [timestamps](https://elevenlabs.io/docs/api-reference/text-to-speech/convert-with-timestamps),
  [models](https://elevenlabs.io/docs/overview/models),
  [v4](https://elevenlabs.io/docs/help-center/product/core-capabilities/text-to-speech/what-is-eleven-v4.md),
  [errors](https://elevenlabs.io/docs/eleven-api/resources/errors.md),
  [keys](https://elevenlabs.io/docs/api-reference/authentication.md),
  [Default voices](https://elevenlabs.io/docs/help-center/product/voices/my-voices/what-are-default-voices.md),
  [Voice Design](https://elevenlabs.io/docs/creative-platform/voices/voice-design)
- Kokoro: [model](https://huggingface.co/hexgrad/Kokoro-82M),
  [voices](https://huggingface.co/hexgrad/Kokoro-82M/blob/main/VOICES.md),
  [package](https://pypi.org/project/kokoro/),
  [timing code](https://github.com/hexgrad/kokoro/blob/main/kokoro/pipeline.py)
