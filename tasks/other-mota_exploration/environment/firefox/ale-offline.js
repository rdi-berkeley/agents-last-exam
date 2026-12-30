// Default preferences (not locked) for this Task's Firefox; see the Task's Dockerfile.
// The content-process fork server cannot start tabs under the container's seccomp profile
// (every tab crashed), so content processes are started directly.
pref("dom.ipc.forkserver.enable", false);
// The game page plays sound from the start (Ruffle's autoplay), as a desktop Flash player would.
pref("media.autoplay.default", 0);
pref("media.autoplay.blocking_policy", 0);
// A Firefox that was killed starts again without the session-restore page or the safe-mode question.
pref("browser.sessionstore.resume_from_crash", false);
pref("toolkit.startup.max_resumed_crashes", -1);
