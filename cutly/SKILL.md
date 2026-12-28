---
name: cutly
description: >-
  Cutly edits videos and photos from plain-language requests. Use it whenever someone wants to edit,
  trim, cut, join, crop, speed up, slow down or filter a video or photo; add captions or subtitles;
  draw on video (circle, arrow, box, highlight, spotlight, label, or their own finger drawing); add
  stickers, emoji, logos, images or picture-in-picture; blur a face or area; zoom in; add music or
  change volume; or export a GIF. Also use it when they say "Cutly", paste a code starting with
  CUTLY1., or ask to change or undo an earlier edit ("move the arrow left", "undo that"), even if
  they never say the word "edit".
---

# Cutly

Turn plain requests ("circle the dog at 0:05", "add captions") into real edits. You cannot watch or
hear video. You see it only as still frames, so look before you place anything and look again after.

Every edit goes into a saved edit list and is re-rendered from the untouched original. That is what
makes "move it left" and "undo that" safe and cheap.

## Commands

`SKILL` is this folder. Keep the project outside it.

```bash
C="python3 SKILL/scripts/cutly.py -p /home/claude/cutly_project"
$C init /mnt/user-data/uploads/clip.mp4    # once per video or photo
$C look                                     # frame sheet with a 0-1 grid -> view cutly_project/look.png
$C add '<json>'                             # one edit or a list of edits
$C preview --at 0:05 --out /home/claude/p.png
$C render --out /mnt/user-data/outputs/clip_cutly.mp4
$C check /mnt/user-data/outputs/clip_cutly.mp4   # -> view cutly_project/check.png
$C list | set ID '<json>' | move ID DX DY | remove ID | undo | redo
```

`look` also takes `--from 0:04 --to 0:06 --count 9` (zoom in on a moment) or `--times 5,5.5`.
To check any other file (a clip to join, an image), run `python3 SKILL/scripts/look.py FILE`.

## The workflow

1. **init**, then **look** and view the sheet. Find the thing the person means and read its position
   off the grid. If it moves or is small, look closer around that time before placing anything.
2. **add** the edits. Read what it prints: warnings, lost tracking, new length.
3. **preview** one frame for the new edit and view it. Is the circle really around the dog? Fix with
   `set` or `move` before spending time on a render.
4. **render**. If it prints `NOT FINISHED`, run the exact same command again until it says `Done`.
   Finished pieces are cached, so nothing is lost if a command times out.
5. **check** the output and **view check.png**. The automatic checks cover size, length and sound.
   Only your eyes can tell whether drawings sit on the right thing, text is readable, and blurs
   cover everything. Fix problems and re-render, at most 3 rounds. If something is still wrong after
   that, say so plainly.
6. **Deliver**: `present_files` with the finished file first and one preview picture
   (`preview --at <best moment> --out /mnt/user-data/outputs/preview.png`).

## What people say → what to add

| They say | Edit |
|---|---|
| circle / box / arrow / underline / cross out / scribble / highlight | `draw` with that `shape` |
| "follow it", or the thing moves | add `"follow": true` |
| "pause while you draw it" | add `"freeze": true` |
| "label it Max" / "add a title" | `draw` `shape: label` |
| "spotlight him" | `draw` `shape: spotlight` |
| "let me draw it myself" | Draw Pad (below) |
| sticker / emoji / logo / "put this image on" / picture-in-picture | `picture` |
| "blur the face / plate" | `blur` with `"follow": true` |
| "zoom in on…" | `zoom` |
| make it vertical / square / wide | `crop` |
| trim / "remove the part where…" / add this clip | `trim`, `cut`, `join` |
| faster / slow motion | `speed` |
| warmer / black and white / brighter… | `filter` |
| fade or transition between parts | `transition`, `fade` |
| music / quieter / mute | `music`, `volume` |
| captions / subtitles | see Captions |
| "as a GIF" | render to a `.gif` path |

Full fields and examples: [references/edit-list.md](references/edit-list.md). Read it the first time
you use a type you haven't used in this conversation.

## Times and positions

- Positions are `[x, y]` from 0 to 1, with `[0, 0]` top-left. Boxes are `[x, y, width, height]` with
  x, y at the top-left corner. Give what you **see in the latest sheet or preview**, even after crops
  and cuts. Cutly converts it so drawings stay on the footage when the timeline changes.
- Times are seconds or `m:ss` in the **current** edit.
- `seen_at` says which moment you read a box from, when it isn't the start:
  `{"type":"blur","box":[…],"seen_at":"0:04","follow":true}` blurs the whole video, tracking both ways.
- Make boxes fit the object snugly. Tracking follows whatever is inside the box.

## Follow-up requests

Run `list` to get IDs, then change the existing edit instead of adding a second one.
"Move the arrow left" → `move draw2 -0.08 0`. "Make it blue and longer" →
`set draw2 '{"color":"blue","dur":5}'`. "Undo that" → `undo`. Then preview, render, check again.
Only the pieces that changed are re-rendered.

## Draw Pad

```bash
$C drawpad --at 0:05 --out /mnt/user-data/outputs/cutly_drawpad.html
```
Present the file and say: open it, draw, tap **Copy code**, paste it here. If copying fails, the code
is also in the box under the button. When a message contains `CUTLY1.`, run
`$C paste 'CUTLY1.…'` (keep the quotes). By default the video pauses while the drawing animates.
`--no-freeze` keeps it playing, `--follow` makes the drawing stick to a moving thing, `--dur 3` sets
how long. Then preview, render and check as usual.

## Captions

**Never invent, guess or "improve" spoken words.** You can't hear the video, so words come only from
the person or from speech-to-text.

1. They gave an SRT or text → use it: `{"type":"captions","srt":"…"}` or `{"type":"captions","text":"…"}`.
2. Otherwise run `python3 SKILL/scripts/transcribe.py VIDEO --out words.json` (run again on
   `NOT FINISHED`), then `{"type":"captions","words_json":"words.json"}`. Show them the transcript,
   because names and unusual words are often wrong.
3. If it says speech-to-text is not available, pass on its two options: send the words, or allow the
   sites it lists.

`"style": "bold"` (default: big words, spoken one highlighted) or `"clean"` (ordinary subtitles).
With plain text or SRT, word timing is **estimated** from loudness or line length. Say so. To fix
sync for plain text, give `start`/`end`; an SRT is the precise option.
Captions are always drawn last, so nothing covers them.

## Blurring faces and private things

There is no automatic face finder here: you place the box. A privacy mistake can't be taken back once
posted, so treat blurs more carefully than decoration:
- Use a box a little larger than the face, and one blur per face.
- Tracking can lose a face that turns, gets covered or leaves the frame. Cutly then widens the blur
  across the gap and warns you. **Look at those frames closely** (`look --from --to`). If anything
  shows, cover that stretch with an extra fixed blur.
- Look through the whole clip for faces that enter later.
- Tell the person to watch it once before sharing, since you only saw still frames.

## Vertical video

App buttons cover the top, bottom and right of vertical video. Cutly keeps titles, anchored pictures
and captions inside the safe area. Drawings must sit on their object, so it only warns about those.
For a crop, look first and set `focus` (or `follow` + `track`) so the subject stays in frame.

## Choose instead of asking

Make a sensible choice (red marker for circles and arrows, yellow highlight, 3 seconds per drawing,
bold captions, music at 0.3 and ducked) and say what you chose in one line. Ask only when you can't
tell what they mean, for example two dogs and "circle the dog".

## How to talk

Short, simple words. Say what you did, what you assumed, and anything they should check. No commands
or file internals unless asked. Example: "Done. I circled the brown dog from 0:05 to 0:08 and the
circle follows it. Say if you want another color."

## Limits (be upfront)

- Still frames only: you can't judge motion smoothness, lip sync or how the sound mix feels.
- Following works for clear objects. It struggles with fast, tiny, blurry or covered ones.
- Music ducking reacts to loud sound in the speech range, not to voices specifically.
- No background removal, object erasing, stabilizing or auto face finding.
- Output is at most 30 fps and 1920 on the long side (`init --full` keeps the size).

Problems or odd results: [references/troubleshooting.md](references/troubleshooting.md).
After changing any script, run `python3 SKILL/scripts/selftest.py --only <group>`.
