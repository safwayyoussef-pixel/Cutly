# Edit list reference

Contents: shared fields · draw · picture · blur · zoom · crop · trim/cut/speed/freeze · join/transition/fade ·
sound · filter · captions · changing edits

`add` takes one object or a list. Positions are 0-1 as seen on screen; times are seconds or "m:ss".

## Shared fields
| Field | Meaning |
|---|---|
| `start`, `end`, `dur` | when it shows. `"end": "end"` means to the end |
| `seen_at` | the moment you read positions from, if not `start` |
| `follow` | stick to a moving object (draw, blur, zoom; crop needs `track`) |

## draw
Default 3 s. `color`: red, yellow, green, blue, white, black, orange, pink, purple, cyan or #rrggbb.
`width` thickness multiplier (1). `draw_time` seconds to draw itself. `freeze: true` pauses the video
while drawing (`hold` extra seconds after, default 1.5; or `dur` for the whole pause).
`screen: true` pins to the screen instead of the footage.

| shape | needs |
|---|---|
| arrow, line, underline, highlight | `from`, `to` |
| circle, box, scribble, cross, spotlight | `box` |
| label | `text`, `pos` (centre); optional `to` draws an arrow to a target; `size` multiplier |

```json
{"type":"draw","shape":"circle","start":"0:05","dur":3,"box":[0.31,0.42,0.18,0.22],"follow":true}
{"type":"draw","shape":"label","start":2,"text":"Max 🐶","pos":[0.3,0.2],"to":[0.4,0.45]}
{"type":"draw","shape":"arrow","start":4,"from":[0.2,0.8],"to":[0.45,0.55],"freeze":true}
```
A label without `to` and `follow` is a title and stays put on screen.
For `follow`, arrows track what is at `to`; give `"track": [x,y,w,h]` to choose exactly what.

## picture
`file` (image or video) or `emoji`. `pos`: top-left, top, top-right, left, center, right,
bottom-left, bottom, bottom-right, or `[x, y]` for its centre. `size` = width as a fraction of the
screen. `anim`: pop (default), fade, none. `outline: true` white sticker edge. `shape`: round, circle.
`rotate` degrees. `opacity` 0-1. A video file becomes picture-in-picture (its sound is not used;
`video_start` skips into it). No times = whole video.
```json
{"type":"picture","file":"/mnt/user-data/uploads/logo.png","pos":"top-right","size":0.15}
{"type":"picture","emoji":"🔥","pos":[0.7,0.3],"size":0.14,"start":3,"dur":2}
```

## blur
`box` required. `style`: pixel (default) or soft. `shape`: ellipse (default) or rect. `strength` 0.3-3.
No times = whole video.
```json
{"type":"blur","box":[0.4,0.18,0.12,0.2],"seen_at":2,"follow":true}
```

## zoom
`box` (zoom to frame it) or `center` + `factor`. `ramp` seconds to ease in and out (0.4). Default 3 s.
```json
{"type":"zoom","start":6,"dur":2,"center":[0.6,0.4],"factor":1.8}
```

## crop
`aspect`: 9:16, 1:1, 16:9, 4:5, 4:3, 3:4 or W:H. `focus`: x (or [x,y]) to keep in view.
`fit`: fill (crop, default) or blur (keep everything, blurred bars). To have the frame follow someone:
`"follow": true, "track": [x,y,w,h], "seen_at": t`. One crop applies to the whole video.

## trim, cut, speed, freeze
```json
{"type":"trim","start":2,"end":14}            keep only this
{"type":"cut","start":"0:05","end":"0:07"}    remove this
{"type":"speed","start":3,"end":5,"factor":0.5}   0.5 slow motion, 2 double speed; no times = all
{"type":"freeze","start":4,"dur":2}           hold one frame
```
Later edits use the times of the new, shorter or longer video.

## join, transition, fade
```json
{"type":"join","file":"/mnt/user-data/uploads/b.mp4"}             "where": "start", "end" or a time
{"type":"join","file":"/mnt/user-data/uploads/end.jpg","dur":2}   a photo as a clip
{"type":"transition","style":"fade","dur":0.5}                    fade, black, slide, wipe
{"type":"fade","in":0.5,"out":1}                                  fade from/to black
```
Transitions apply only at real cuts and joins. `"at": [1]` picks which (1 = the first). Later
transitions override earlier ones at the same cut. fade, slide and wipe overlap the clips, so the
video gets shorter by `dur` at each; black keeps the length.

## Sound
```json
{"type":"music","file":"/mnt/user-data/uploads/song.mp3","volume":0.3,"duck":true,"start":0}
{"type":"volume","factor":0,"start":2,"end":4}    0 mutes, 0.5 half, 2 double
```
Music loops to fill and fades out. `volume` changes the video's own sound, not the music.
To use a sound effect or voice-over, add it as `music` with `duck: false` and a `start`
(one music track at a time; it loops).

## filter
`name`: bw, warm, cool, bright, contrast, vivid, vintage, soft, sharpen, vignette. `strength` 0-2.

## captions
One of `srt` (path), `text` (their words), `words_json` (from transcribe.py).
`style` bold or clean, `highlight` color, `pos_y` 0-1, `size` multiplier, `upper` true/false.
`start`/`end` limit where plain text goes. SRT times are read as times in the original video;
add `"times": "output"` if the SRT was written for the edited one. `"source": "s2"` captions a
joined clip. To fix one wrong word, edit its `"w"` in `project.json`, or re-add with a corrected file.

## Changing edits
`set ID '{…}'` changes only the fields given. `move ID DX DY` nudges by screen fractions
(left and up are negative). `remove ID` deletes one; `undo`/`redo` step through changes.
Trims and cuts are changed by removing and adding again.
