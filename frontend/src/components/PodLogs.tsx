import { ArrowDownToLine, ChevronDown, ChevronUp, Download, Loader2, ScrollText, Search, X } from "lucide-react";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type PointerEvent as ReactPointerEvent, type ReactNode } from "react";
import { api } from "../api";
import { usePersistent } from "../hooks";
import type { PodInfo } from "../types";

interface Props {
  clusterId: string;
  node: string;
  pod: PodInfo;
  onClose: () => void;
}

// as OpenLens: 500 lines first, 500 more each time the list is scrolled to the top
const TAIL = 500;
const POLL_MS = 5000; // new lines of a running container
const MIN_HEIGHT = 180;

/** "2026-12-07T13:22:01.123456789Z text" -> ["2026-12-07T13:22:01.123456789Z", "text"]; no timestamp -> [null, line]. */
function splitLine(line: string): [string | null, string] {
  const m = /^(\d\S*) ?([\s\S]*)$/.exec(line);
  return m ? [m[1], m[2]] : [null, line];
}

const pad = (n: number, w = 2) => String(n).padStart(w, "0");

/** The kubelet's RFC 3339 timestamp in local time: 2026-12-07 14:22:01.123. */
function localTime(ts: string): string {
  const d = new Date(ts.replace(/(\.\d{3})\d+/, "$1")); // JS reads milliseconds, not nanoseconds
  if (Number.isNaN(d.getTime())) return ts;
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}.${pad(d.getMilliseconds(), 3)}`;
}

/** A line as shown: its text, with its local time first when timestamps are on. */
const shown = (line: string, timestamps: boolean) => {
  const [ts, text] = splitLine(line);
  return timestamps && ts ? `${localTime(ts)} ${text}` : text;
};

function download(name: string, text: string) {
  const url = URL.createObjectURL(new Blob([text], { type: "text/plain" }));
  const a = Object.assign(document.createElement("a"), { href: url, download: name });
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/**
 * A pod's logs at the bottom of the page, as OpenLens' Logs tab shows them: the last 500 lines of one container,
 * more when scrolled to the top, new lines every few seconds while it runs. Timestamps, the previous run (before the
 * last restart), wrapping, search and download.
 */
export function PodLogs({ clusterId, node, pod, onClose }: Props) {
  const containers = useMemo(
    () => [...pod.containers.filter((c) => !c.init), ...pod.containers.filter((c) => c.init)],
    [pod.containers],
  );
  const [container, setContainer] = useState<string | null>(containers[0]?.name ?? null);
  const [previous, setPrevious] = useState(false);
  const [timestamps, setTimestamps] = usePersistent<boolean>("logTimestamps", false);
  const [wrap, setWrap] = usePersistent<boolean>("logWrap", true);
  const [storedHeight, setHeight] = usePersistent<number>("logHeight", 380);
  const [height, setLiveHeight] = useState(storedHeight);
  const [lines, setLines] = useState<string[]>([]);
  const [more, setMore] = useState(false);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [atBottom, setAtBottom] = useState(true);
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const [downloading, setDownloading] = useState(false);

  const listRef = useRef<HTMLDivElement>(null);
  const searchRef = useRef<HTMLInputElement>(null);
  const run = useRef(0); // which load is current: a container or "previous" change starts a new one
  const stick = useRef(true); // keep the newest line in view (the list was at the bottom)
  const keepFromBottom = useRef<number | null>(null); // after loading older lines: stay on the same line

  const current = containers.find((c) => c.name === container);
  const ask = useCallback(
    (o: { tail?: number; after?: string | null; all?: boolean }) =>
      api.podLogs(clusterId, node, pod.namespace, pod.name, { container, previous, ...o }),
    [clusterId, node, pod.namespace, pod.name, container, previous],
  );

  // first load: the last 500 lines, whenever the container or "previous" changes
  useEffect(() => {
    const mine = ++run.current;
    setLines([]);
    setMore(false);
    setError(null);
    setLoading(true);
    stick.current = true;
    ask({ tail: TAIL })
      .then((r) => {
        if (run.current !== mine) return;
        setLines(r.lines);
        setMore(r.more);
      })
      .catch((e) => run.current === mine && setError(e instanceof Error ? e.message : String(e)))
      .finally(() => run.current === mine && setLoading(false));
  }, [ask]);

  // new lines of the running container (the previous run has ended: nothing new comes)
  const lastLine = lines[lines.length - 1];
  useEffect(() => {
    if (previous || loading || error) return;
    const mine = run.current;
    const t = setInterval(() => {
      const after = lastLine ? splitLine(lastLine)[0] : null;
      ask(after ? { after } : { tail: TAIL })
        .then((r) => {
          if (run.current !== mine || !r.lines.length) return;
          if (after) setLines((old) => [...old, ...r.lines]);
          else {
            setLines(r.lines);
            setMore(r.more);
          }
        })
        .catch(() => undefined); // a missed poll is tried again on the next one
    }, POLL_MS);
    return () => clearInterval(t);
  }, [ask, previous, loading, error, lastLine]);

  /** 500 more older lines (the whole tail again, as OpenLens asks for it). */
  const loadOlder = useCallback(() => {
    if (!more || loadingMore || loading) return;
    const mine = run.current;
    setLoadingMore(true);
    ask({ tail: lines.length + TAIL })
      .then((r) => {
        if (run.current !== mine) return;
        const el = listRef.current;
        keepFromBottom.current = el ? el.scrollHeight - el.scrollTop : null;
        setLines(r.lines);
        setMore(r.more);
      })
      .catch((e) => run.current === mine && setError(e instanceof Error ? e.message : String(e)))
      .finally(() => run.current === mine && setLoadingMore(false));
  }, [ask, more, loadingMore, loading, lines.length]);

  // after new lines: stay at the bottom when it was there, or on the same line after older ones came in above
  useLayoutEffect(() => {
    const el = listRef.current;
    if (!el) return;
    if (keepFromBottom.current != null) {
      el.scrollTop = el.scrollHeight - keepFromBottom.current;
      keepFromBottom.current = null;
    } else if (stick.current) el.scrollTop = el.scrollHeight;
  }, [lines, wrap, timestamps]);

  const onScroll = () => {
    const el = listRef.current;
    if (!el) return;
    const bottom = el.scrollHeight - el.scrollTop - el.clientHeight < 24;
    stick.current = bottom;
    setAtBottom(bottom);
    if (el.scrollTop < 40) loadOlder();
  };
  const toBottom = () => {
    const el = listRef.current;
    if (el) el.scrollTop = el.scrollHeight;
    stick.current = true;
    setAtBottom(true);
  };

  // search: case-insensitive, in the text as shown; Enter / ↓ next, Shift+Enter / ↑ previous
  const texts = useMemo(() => lines.map((l) => shown(l, timestamps)), [lines, timestamps]);
  const q = query.trim().toLowerCase();
  const matches = useMemo(() => {
    const out: { line: number; at: number }[] = [];
    if (!q) return out;
    texts.forEach((t, line) => {
      const low = t.toLowerCase();
      for (let at = low.indexOf(q); at !== -1; at = low.indexOf(q, at + q.length)) out.push({ line, at });
    });
    return out;
  }, [texts, q]);
  const activeIndex = matches.length ? Math.min(active, matches.length - 1) : -1;
  const step = (d: number) => matches.length && setActive((activeIndex + d + matches.length) % matches.length);
  useEffect(() => setActive(0), [q]);
  useEffect(() => {
    if (activeIndex < 0) return;
    stick.current = false;
    listRef.current?.querySelector("mark.active")?.scrollIntoView({ block: "center" });
  }, [activeIndex, q]);

  // Escape: clear the search first, then close; Ctrl+F: search
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        if (document.activeElement === searchRef.current && query) setQuery("");
        else onClose();
      } else if ((e.ctrlKey || e.metaKey) && e.key === "f") {
        e.preventDefault();
        searchRef.current?.focus();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose, query]);

  // drag the top edge to resize, as the OpenLens dock
  const startResize = (e: ReactPointerEvent) => {
    e.preventDefault();
    let h = height;
    const move = (ev: PointerEvent) => {
      h = Math.max(MIN_HEIGHT, Math.min(window.innerHeight - 80, window.innerHeight - ev.clientY));
      setLiveHeight(h);
    };
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      setHeight(h);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  };

  const fileName = `${pod.name}${container ? `-${container}` : ""}${previous ? "-previous" : ""}.log`;
  async function downloadAll() {
    setDownloading(true);
    try {
      const r = await ask({ all: true });
      download(fileName, r.lines.map((l) => shown(l, timestamps)).join("\n") + "\n");
    } catch (e) {
      setError(`Could not download the logs: ${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setDownloading(false);
    }
  }

  // one line, with the search matches marked
  let n = 0; // index of the first match on this line, across all lines
  const lineView = (text: string, line: number): ReactNode => {
    if (!q || !text.toLowerCase().includes(q)) return text || " ";
    const parts: ReactNode[] = [];
    let from = 0;
    while (n < matches.length && matches[n].line === line) {
      const { at } = matches[n];
      parts.push(text.slice(from, at), <mark key={at} className={n === activeIndex ? "active" : ""}>{text.slice(at, at + q.length)}</mark>);
      from = at + q.length;
      n++;
    }
    parts.push(text.slice(from));
    return parts;
  };
  const first = lines.length ? splitLine(lines[0])[0] : null;
  const restarts = current?.restarts ?? 0;

  return (
    <>
      {/* room under the page, so its end can be scrolled above the panel */}
      <div style={{ height }} aria-hidden />
      <section className="log-dock" style={{ height }} role="dialog" aria-label={`Logs of pod ${pod.name}`}>
        <div className="log-resize" onPointerDown={startResize} title="Drag to resize" />
        <header className="log-head">
          <div className="log-title">
            <ScrollText size={16} aria-hidden />
            <strong>Logs</strong>
            <span className="wrap">{pod.name}</span>
            <span className="faint small">{pod.namespace}</span>
          </div>
          <div className="log-controls">
            {containers.length > 0 && (
              <select className="select" value={container ?? ""} onChange={(e) => setContainer(e.target.value)} aria-label="Container">
                {containers.map((c) => (
                  <option key={`${c.init}-${c.name}`} value={c.name}>
                    {c.name}{c.init ? " (init)" : ""}
                  </option>
                ))}
              </select>
            )}
            <label className="toggle" title="The time Kubernetes stored with each line, in your time zone">
              <input type="checkbox" checked={!!timestamps} onChange={(e) => setTimestamps(e.target.checked)} />
              Timestamps
            </label>
            <label
              className="toggle"
              title={restarts ? `The run before the last restart (${restarts} restart${restarts === 1 ? "" : "s"})` : "The container has not restarted: there is no previous run"}
            >
              <input type="checkbox" checked={previous} disabled={!previous && !restarts} onChange={(e) => setPrevious(e.target.checked)} />
              Previous container
            </label>
            <label className="toggle">
              <input type="checkbox" checked={!!wrap} onChange={(e) => setWrap(e.target.checked)} />
              Wrap
            </label>
            <label className="search log-search">
              <Search size={14} aria-hidden />
              <input
                ref={searchRef}
                className="input"
                type="search"
                placeholder="Search"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === "ArrowDown") (e.preventDefault(), step(e.shiftKey ? -1 : 1));
                  if (e.key === "ArrowUp") (e.preventDefault(), step(-1));
                }}
                aria-label="Search the logs"
              />
            </label>
            {q && (
              <span className="small muted tabular log-count">
                {matches.length ? `${activeIndex + 1} / ${matches.length}` : "0 / 0"}
                <button type="button" className="btn ghost" onClick={() => step(-1)} disabled={!matches.length} aria-label="Previous match">
                  <ChevronUp size={15} aria-hidden />
                </button>
                <button type="button" className="btn ghost" onClick={() => step(1)} disabled={!matches.length} aria-label="Next match">
                  <ChevronDown size={15} aria-hidden />
                </button>
              </span>
            )}
            <details className="log-download">
              <summary className="btn small-btn" aria-label="Download">
                {downloading ? <Loader2 size={15} className="spin" aria-hidden /> : <Download size={15} aria-hidden />} Download
              </summary>
              <div className="log-menu">
                <button
                  type="button"
                  className="btn ghost"
                  disabled={!lines.length}
                  onClick={(e) => {
                    download(fileName, texts.join("\n") + "\n");
                    e.currentTarget.closest("details")?.removeAttribute("open");
                  }}
                >
                  Lines shown ({lines.length})
                </button>
                <button
                  type="button"
                  className="btn ghost"
                  disabled={downloading}
                  onClick={(e) => {
                    e.currentTarget.closest("details")?.removeAttribute("open");
                    void downloadAll();
                  }}
                >
                  The whole log
                </button>
              </div>
            </details>
            <button type="button" className="btn ghost" onClick={onClose} aria-label="Close logs" title="Close (Esc)">
              <X size={18} aria-hidden />
            </button>
          </div>
        </header>

        <div className={`log-lines ${wrap ? "wrap-lines" : ""}`} ref={listRef} onScroll={onScroll}>
          {loading ? (
            <p className="log-note">
              <Loader2 size={15} className="spin" aria-hidden /> Loading logs…
            </p>
          ) : error && !lines.length ? (
            <p className="log-note text-unhealthy">{error}</p>
          ) : !lines.length ? (
            <p className="log-note">No log lines{previous ? " in the previous run" : " yet"}.</p>
          ) : (
            <>
              <p className="log-note small">
                {loadingMore ? (
                  <>
                    <Loader2 size={14} className="spin" aria-hidden /> Loading older lines…
                  </>
                ) : more ? (
                  "Scroll up for older lines"
                ) : (
                  `Start of the log${first ? `, ${localTime(first)}` : ""}`
                )}
              </p>
              {texts.map((t, i) => (
                <div className="log-line" key={i}>
                  {lineView(t, i)}
                </div>
              ))}
              {error && <p className="log-note text-unhealthy">{error}</p>}
            </>
          )}
        </div>
        {!atBottom && lines.length > 0 && (
          <button type="button" className="btn small-btn log-to-bottom" onClick={toBottom}>
            <ArrowDownToLine size={15} aria-hidden /> Newest
          </button>
        )}
      </section>
    </>
  );
}
