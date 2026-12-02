# Narrated tutorials

A tutorial teaches one real task. Where these rules conflict with the promo rules, follow these. The rules for
real UI, privacy, honesty, readability, safe areas and the user's device still apply.

## Plan
- Ask what the viewer should be able to do by the end, what they need first (an account, a permission, some
  data), the maximum length, and whether they want quiet music. No music is the default.
- **Cover one task per video.** If there are several, make several videos instead of rushing.
- Use an introduction (the goal, and anything needed first), one scene per step, then a recap. If the brand has
  a logo animation, end on it in full, and start any line in that scene after it finishes. A marketing CTA isn't needed.
- **Do every step in the real app before writing the script.** Use the exact labels on screen. Never skip a
  required step, or show a result the app doesn't produce. If the app changes, check the steps again.

## Script
- Use one action per sentence, in order. Say where it is, then what to do: "At the bottom, tap Add."
- Aim for at most 2.5 words per second. Put each instruction on its own line in `narration.json`. A step can
  have several lines. Use `lead` to leave time for the action on screen before the next line.
- Set `"kind": "tutorial"`. This leaves 0.8 s after a scene's last line so the result stays visible, and
  keeps any music 20 dB below the voice. If the result needs longer, raise the scene's approved minimum.
- For no music, set `"music": "none"` in `timeline.json` and leave `BEAT_FRAMES` empty. If you need UI sounds, run
  `compose.py --sfx-only`. `bpm` still sets the scene grid: at 120 BPM, a beat is half a second.

## Picture
- Keep the whole action and its result visible, at a speed the viewer can follow. Make each press
  land on its verb. With ElevenLabs v4, or with no word times, use `lineFrame`, which gives the start of the line. So
  start the line with the action, or let the picture follow the line. Use `wordFrame` only with word times that have
  been checked. `Tap`'s press starts 4 f before its `at` frame. For other controls, start early enough that the press
  lands on that frame.
- Use real recordings at normal speed. A long wait can be cut or sped up only if that's clear on screen.
- Use slow zooms to make small controls readable. Never cover the control being explained. Keep the layout
  consistent, so viewers always know where to look.
- **It must work on mute:** give each step a short title, such as "2. Tap Add". Full captions aren't included.
- Skip the promo hook, the 20-30 second length, a proof moment in every scene, fast cuts, and the rules
  that make each scene use a different layout or recipe.

## Long videos
- **Before Studio, stills or any render, follow the API key warning in `audio.md`.** The user approves the voice and
  stills before the full render. Preview risky sections with
  `pnpm exec remotion render Promo out/part.mp4 --frames=900-1200 --concurrency=2`.
- Time a short section first, then tell the user how long the full render may take. Split renders aren't supported.
- The generated harmony repeats, so it can get repetitive in a long video. A custom track must last the
  whole video, because it isn't looped.

## Checks
- Run `voice.py verify`, then compare every step with the real app one last time.
- Planned pauses can make `motion_check.py` report `FROZEN` or "slideshow-ish". Look at each one and explain it,
  but don't add movement just to remove a warning.
- Give the fresh-eyes reviewer the script and frames. Ask them to list the steps, and flag anything missing,
  unclear, or out of order. They can't hear the audio, so the user still has to approve the voice.
