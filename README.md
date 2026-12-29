<img src="logo.png" alt="Cutly logo" width="128">

# Cutly

A skill that lets Claude edit videos and photos from plain-language requests.

## What it can do

- Trim, cut, join, crop, speed up, slow down and filter
- Add captions
- Draw on video: circles, arrows, boxes, highlights, spotlights, labels or your own drawing
- Add stickers, logos and picture-in-picture
- Blur a face or area, and zoom in
- Add music, change volume, export a GIF
- Change or undo earlier edits

## Install

1. On this page, tap **Code > Download ZIP** and extract it.
2. Zip the `cutly` folder (the one with `SKILL.md` inside).
3. In Claude, open **Customize > Skills** and upload that zip. Code execution must be turned on.

## Try it

Upload a video and say: "Use Cutly to circle the dog and add captions."

## Good to know

- Claude sees video only as still frames, so watch the result before sharing it, especially blurs.
- It has no automatic face finder, background removal or stabilizing.

## Folder layout

- `cutly/SKILL.md` – instructions for Claude
- `cutly/scripts/` – the editing code
- `cutly/references/` – edit types and troubleshooting
- `cutly/assets/` – the drawing pad
