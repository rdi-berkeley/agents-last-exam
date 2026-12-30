The machine has 4 CPUs, 15 GB of memory and 20 GB of disk, and no network. `OMP_NUM_THREADS` is 4; Python's `os.cpu_count()` and ffmpeg report the host's CPUs, so size worker pools by the 4.

You are the archival assistant editor at a film-restoration studio. Before the scan-and-remaster pass on Yasuji Murata's 1931 animation begins, the restoration team needs your shot log and continuity report of the access copy, as the work order requests.

- Work order: `/media/user/data/agenthle/visual_media/video_storyboard_001/base/input/work_order.docx`
- Access copy: `/media/user/data/agenthle/visual_media/video_storyboard_001/base/input/Yasuji_Murata-_A_Wolf_is_a_Wolf_(1931).ogv`
- Cover the whole access copy on its own presentation timeline, starting at 00:00:00:00. Locate each clear cut and give each shot and card its own in and out, even within a group. Aim for frame accuracy (tenths of seconds are fine); allow for fades or dissolves and distinguish cards from blank intervals. Elapsed times, display-frame numbers and drop- or non-drop-frame timecodes are all fine. Make the units and end convention clear; consecutive starts can imply ends.
- Record only what is on the copy. Identify the subjects and action across cuts, the wording of each card (transcription or faithful translation; both should agree if supplied), and relevant continuity and condition notes. Put times and descriptions in readable document-body text, including tables if useful. Pictures may supplement, not replace, this text.
- Deliver the log as a Word document at `/media/user/data/agenthle/visual_media/video_storyboard_001/base/output/storyboard.docx`. Any DOCX-capable workflow on the machine will do, for example LibreOffice Writer (`soffice --writer`).

Complete the task fully autonomously; no user will intervene.
When finished, terminate all child processes you started.
The user will evaluate your performance based on your delivered artifacts.
