# Synchronize a piano score to its recording

The file `/home/user/input/recording.wav` is an original solo piano recording of
the first movement of Robert Schumann's *Faschingsschwank aus Wien*, Op. 26.
Determine by ear the elapsed time at which each measure's downbeat occurs, and
make a score-following video synchronized to this recording. No score, tempo, or
measure count is supplied.

Use listening and manual playback/positioning to determine the timestamps.
You may play the recording in a media player. Do not use audio-analysis tools,
scripts, or libraries to compute or estimate timestamps.

Find the score on **imslp.org** yourself. Choose a legible high-resolution scan
of a historical edition marked **Public Domain**, not an edition with a
territorial copyright restriction. Check the edition and its contributors so
that it is suitable for worldwide public-domain use. Account for differences
between the score and the performance, including repeats and pickups.

Number the complete measures consecutively from 1 in performance order. An
initial upbeat belongs before measure 1, not to an extra numbered measure;
split bars across a system break or section boundary are still one measure.
If a passage is repeated in the performance, count each performed occurrence.
Times are seconds from the beginning of the supplied WAV, not from its first
sounding note.

In **Shotcut**, import the original recording as audio and the scanned score
pages or images as video. Add a clearly visible red vertical line at the current
measure's start, changing to the next measure at each timestamp. The line should
identify the correct music on the displayed score throughout playback; natural
line and page changes are expected. Keep the notation readable and the complete
original recording audible, at its original speed and position, without adding
or removing time. Build the indicator manually in Shotcut's timeline; do not
generate or edit the project's XML directly.

This environment uses **Shotcut 26.8.1 on Linux** in place of the Windows
desktop. Shotcut, a browser, a PDF viewer, media playback, and PDF-to-image
conversion tools are installed. The business deliverables are unchanged.

Deliver exactly these two required files in `/home/user/output/`:

- `measures.txt`: plain UTF-8 text with one row per complete performed measure,
  in order. Each row has the measure number, whitespace, and the nonnegative
  elapsed time in seconds to **three decimal places**. Do not include a heading
  or commentary. The format is `<measure> <seconds>`.
- `score_sync.mp4`: a playable MP4 video with the readable score, synchronized
  red indicator, and the full original audio. The video should cover the same
  time span as the WAV, including its opening and ending silence or decay.
  In the MP4's `comment` metadata, identify the actual score source using its
  IMSLP file number (for example, `IMSLP #<file number>`), or its IMSLP
  ImagefromIndex/ReverseLookup URL. Identify each source if you combine editions.

You do not need to submit a Shotcut project, downloaded score, or separate report.
