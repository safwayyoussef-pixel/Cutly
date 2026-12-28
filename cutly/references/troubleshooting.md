# Troubleshooting

**A command timed out or printed NOT FINISHED.** Run the same render again. For a very slow machine
add `--budget 100`. Speed seen in testing: about 20 frames per second at 1080x1920 on one core, so a
1-minute video is about 90 seconds of work.

**The project folder is gone** (new session). The edit list lived there. Run `init` again and re-add
the edits from the conversation.

**Drawing is off target.** Positions must come from the current sheet or preview. `look --times T`
at the exact moment, then `set ID '{"box":[…],"seen_at":T}'`.

**Tracking lost the object.** Try a tighter box, or pick `seen_at` where the object is large and
clear. If it still fails, use several short fixed drawings or blurs, one per stretch.

**A draw vanishes partway with follow.** Cutly hides a followed drawing while its object is lost.
That is in the warnings. Use a fixed drawing if the tracker is wrong.

**Text shows empty boxes.** No installed font has those characters. Tell the person.

**Chinese or Japanese captions look tiny.** Lines break at spaces. Put spaces or line breaks where
the text should wrap.

**Captions out of sync.** Word timing is estimated unless it came from transcribe.py. Ask for an SRT,
or add captions in several parts with `start` and `end`.

**Phone HDR video looks flat or different.** It is converted to normal color (SDR). That is expected.

**Speech-to-text blocked.** transcribe.py prints the sites to allow. A local faster-whisper model
folder also works: `--model /path/to/folder`.

**Photos.** Render to .jpg or .png. To get an animated drawing on a photo, render to .mp4 or .gif
with `--seconds 5`.
