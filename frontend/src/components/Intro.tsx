import { Server } from "lucide-react";
import { useEffect, useState } from "react";

const SEEN_KEY = "introSeen";
const SHOW_MS = 1100; // then it fades out (INTRO_FADE_MS), about 1.4 s in all
const INTRO_FADE_MS = 300;

/** Once per browser tab (sessionStorage), and never for people who asked their system for less motion. */
function shouldShow(): boolean {
  try {
    if (sessionStorage.getItem(SEEN_KEY)) return false;
  } catch {
    return false; // storage blocked: better no intro than one on every page
  }
  return !window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
}

/**
 * A short opening when the dashboard is first opened in a tab: the mark, the name, a filling line, then it fades.
 * The page loads underneath meanwhile, so it costs no time; a click skips it.
 */
export function Intro() {
  const [show, setShow] = useState(shouldShow);
  const [leaving, setLeaving] = useState(false);

  useEffect(() => {
    if (!show) return;
    try {
      sessionStorage.setItem(SEEN_KEY, "1");
    } catch {
      /* not remembered: it shows again next time */
    }
    const fade = setTimeout(() => setLeaving(true), SHOW_MS);
    const gone = setTimeout(() => setShow(false), SHOW_MS + INTRO_FADE_MS);
    return () => {
      clearTimeout(fade);
      clearTimeout(gone);
    };
  }, [show]);

  if (!show) return null;
  const skip = () => {
    setLeaving(true);
    setTimeout(() => setShow(false), INTRO_FADE_MS);
  };
  return (
    <div className={`intro ${leaving ? "leaving" : ""}`} onClick={skip} aria-hidden>
      <span className="intro-mark">
        <Server size={30} />
      </span>
      <span className="intro-name">VM Dashboard</span>
      <span className="intro-sub">Cluster health at a glance</span>
      <span className="intro-bar">
        <span />
      </span>
    </div>
  );
}
