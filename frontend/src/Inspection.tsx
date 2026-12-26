import {useEffect, useRef} from "react";
import "./inspection.css";

type Asset = {id: string; name: string; has_audio?: boolean};
type Interval = {start_ms: number; end_ms: number};
type Caption = Interval & {text: string};
type Placement = Interval & {output_start_ms: number; fade_in_ms?: number; fade_out_ms?: number};
type Dialogue = Placement & {source_id: string; source_gain_db?: number};
type Background = Placement & {
  music_id: string; output_end_ms?: number; gain_db: number; loop: boolean;
  gain_keyframes?: {time_ms: number; gain_db: number}[];
};
type AudioRecipe = {
  source_gain_db?: number; dialogue?: Dialogue[]; background?: Background; backgrounds?: Background[];
  ducking?: {enabled: boolean; depth_db: number};
};
type Treatment = {denoise: string; normalization_gain_db: number; compress: boolean};
type Processing = {segments?: Treatment[]; dialogue?: Treatment[]};
type Point = {x: number; y: number};
type Segment = Dialogue & {
  output_end_ms: number; speed?: number; freeze_ms?: number;
  speed_ramp?: {start: number; end: number; steps: number};
  zoom_start?: number; zoom_end?: number; crop?: Point & {width: number; height: number}; focus?: Point;
  transition_out?: {type: string; duration_ms: number};
  audio_fade_in_ms?: number; audio_fade_out_ms?: number;
  color?: Record<string, number | boolean>; captions?: Caption[];
};
export type Rendition = {
  id: string; kind: string; state: string; error: string; progress: number; stage: string;
  cancel_requested: boolean; artifacts_purged: boolean; available: boolean; created_at: string;
  width: number; height: number; fps: number;
  clip_times?: {output_start_ms:number; output_end_ms:number}[];
};
export type Edit = {
  id: string; project_id: string; composition_id: string; number: number; created_at: string; duration_ms: number;
  segments: Segment[]; renditions: Rendition[]; audio?: AudioRecipe; audio_processing?: Processing;
  video?: {aspect_ratio?: string; fit?: string; overlays?: Caption[]};
};
type Props = {
  edit: Edit; sources: Asset[]; music: Asset[]; onSeek: (ms: number) => void;
  position: number; playable: boolean;
};

const seconds = (ms: number) => (ms / 1000).toFixed(3) + " s";
const range = (a: number, b: number) => seconds(a) + " – " + seconds(b);
const percent = (n: number) => Math.round(n * 1000) / 10 + "%";
const parts = (...values: (string | undefined | false)[]) => values.filter(Boolean).join(" · ");

function fades(start = 0, end = 0) {
  return parts(start > 0 && "Fade in " + seconds(start), end > 0 && "Fade out " + seconds(end));
}

function effects(s: Segment) {
  const {speed_ramp: ramp, transition_out: transition, crop, focus} = s;
  const zoom = s.zoom_start ?? 1, end = s.zoom_end ?? zoom;
  const colors = Object.entries(s.color ?? {}).map(([name, value]) =>
    name === "monochrome" ? !!value && "Black & white" : name + " " + value);
  return parts(
    ramp ? `Ramp ${ramp.start}× → ${ramp.end}× (${ramp.steps} steps)` : s.speed !== undefined && s.speed + "× speed",
    !!s.freeze_ms && "Freeze " + seconds(s.freeze_ms),
    zoom !== end ? `Zoom ${zoom}× → ${end}×` : zoom !== 1 && "Zoom " + zoom + "×",
    crop && `Crop ${percent(crop.width)} × ${percent(crop.height)} at ${percent(crop.x)}, ${percent(crop.y)}`,
    focus && `Focus ${percent(focus.x)}, ${percent(focus.y)}`,
    ...colors, fades(s.fade_in_ms, s.fade_out_ms),
    transition && transition.type.replaceAll("_", " ") + " " + seconds(transition.duration_ms)
  );
}

function audioInfo(cue: Segment | Dialogue, audio?: AudioRecipe, treatment?: Treatment) {
  const gain = cue.source_gain_db ?? audio?.source_gain_db ?? 0;
  const start = "audio_fade_in_ms" in cue ? cue.audio_fade_in_ms : undefined;
  const end = "audio_fade_out_ms" in cue ? cue.audio_fade_out_ms : undefined;
  return parts(gain + " dB", fades(start ?? cue.fade_in_ms, end ?? cue.fade_out_ms),
    treatment && "Denoise " + treatment.denoise,
    !!treatment?.normalization_gain_db && "Normalization " + treatment.normalization_gain_db + " dB",
    treatment?.compress && "Compression");
}

// The original clip boundaries come from the saved recipe clock. Internal speed
// ramp steps are not cuts. The incoming clip takes focus during a transition.
export function Inspection({edit, sources, music, position, playable, onSeek}: Props) {
  const {segments, audio, audio_processing: processing, video} = edit;
  const tracks = audio?.backgrounds ?? (audio?.background ? [audio.background] : []);
  const active = segments.reduce((index, s, i) => s.output_start_ms <= position ? i : index, 0);
  const strip = useRef<HTMLDivElement>(null);
  const list = useRef<HTMLOListElement>(null);
  useEffect(() => {
    // Follow playback locally without moving the page, keyboard focus or player.
    const row = list.current, bar = strip.current;
    const clip = row?.children[active] as HTMLElement | undefined;
    const block = bar?.children[active] as HTMLElement | undefined;
    if (row && clip && !row.contains(document.activeElement) &&
      (clip.offsetTop < row.scrollTop || clip.offsetTop + clip.offsetHeight > row.scrollTop + row.clientHeight)) {
      row.scrollTop = clip.offsetTop;
    }
    if (bar && block && !bar.contains(document.activeElement) &&
      (block.offsetLeft < bar.scrollLeft || block.offsetLeft + block.offsetWidth > bar.scrollLeft + bar.clientWidth)) {
      bar.scrollLeft = block.offsetLeft;
    }
  }, [active, edit.id]);
  const source = (s: Dialogue) => sources.find(asset => asset.id === s.source_id);
  const seek = (time: number, title: string) => playable
    ? <button className="inspect-jump" type="button" aria-label={`Jump to ${title} at ${seconds(time)}`}
              onClick={() => onSeek(time)}>{seconds(time)}</button>
    : <span className="inspect-time">{seconds(time)}</span>;

  return <section className="inspection" aria-label="Saved edit decisions">
    <div className="inspect-head">
      <h2>Edit decisions</h2>
      <span>Clip {active + 1} of {segments.length}</span>
    </div>
    <p>{parts(video?.aspect_ratio, video?.fit, playable
      ? "Select a clip to jump to its start." : "Playback is unavailable for this version.")}</p>
    <div className="inspect-sequence" ref={strip} tabIndex={playable ? undefined : 0} role="group" aria-label="Clip sequence">
      {segments.map((s, i) => <button key={i} type="button" disabled={!playable}
        aria-label={`Clip ${i+1}, ${source(s)?.name ?? s.source_id}, ${seconds(s.output_start_ms)}`}
        aria-current={i === active ? "time" : undefined}
        style={{flexGrow: s.output_end_ms - s.output_start_ms}}
        onClick={() => onSeek(s.output_start_ms)}>{i + 1}</button>)}
    </div>
    <div className="inspect-sound">
      {audio?.dialogue ? (audio.dialogue.length ? "Independent dialogue" : "Source audio disabled") : "Linked audio"}
      {" · "}{tracks.length ? `${tracks.length} music ${tracks.length === 1 ? "track" : "tracks"}` : "No background music"}
      {audio?.ducking?.enabled && ` · Ducking ${audio.ducking.depth_db} dB`}
    </div>
    <ol ref={list} tabIndex={playable ? undefined : 0} className="inspect-list" aria-label="Clip details">
      {segments.map((s, i) => {
        const asset = source(s);
        const description = effects(s);
        return <li key={i} aria-current={i === active ? "time" : undefined}>
          <div className="inspect-head">
            <strong>{i + 1}. {asset?.name ?? s.source_id}</strong>
            {seek(s.output_start_ms, "clip " + (i + 1))}
          </div>
          <p>Original {range(s.start_ms, s.end_ms)}</p>
          <p>Output {range(s.output_start_ms, s.output_end_ms)}</p>
          {description && <p className="inspect-effects">{description}</p>}
          {!audio?.dialogue && <p>{asset?.has_audio === false ? "Silent source"
            : "Audio " + audioInfo(s, audio, processing?.segments?.[i])}</p>}
          {s.captions?.map((c, j) => <p key={j}>Caption “{c.text}”</p>)}
        </li>;
      })}
    </ol>
    {!!audio?.dialogue?.length && <details>
      <summary>Dialogue · {audio.dialogue.length}</summary>
      {audio.dialogue.map((cue, i) => <div className="inspect-cue" key={i}>
        <div className="inspect-head">
          <strong>Dialogue · {source(cue)?.name ?? cue.source_id}</strong>
          {seek(cue.output_start_ms, "dialogue " + (i + 1))}
        </div>
        <p>Original {range(cue.start_ms, cue.end_ms)}</p>
        <p>Output {range(cue.output_start_ms, cue.output_start_ms + cue.end_ms - cue.start_ms)}</p>
        <p>{audioInfo(cue, audio, processing?.dialogue?.[i])}</p>
      </div>)}
    </details>}
    {!!tracks.length && <details>
      <summary>Background music · {tracks.length}</summary>
      {tracks.map((track, i) => {
        const {output_start_ms: start, output_end_ms: end = edit.duration_ms} = track;
        const finish = track.loop ? end : Math.min(end, start + track.end_ms - track.start_ms);
        return <div className="inspect-cue" key={i}>
          <div className="inspect-head">
            <strong>Music · {music.find(m => m.id === track.music_id)?.name ?? track.music_id}</strong>
            {seek(start, "music " + (i + 1))}
          </div>
          <p>Output {range(start, finish)}{track.loop && " · Loop"}</p>
          <p>{parts(track.gain_keyframes?.map(k => k.gain_db + " dB at " + seconds(start + k.time_ms)).join(" → ")
            ?? track.gain_db + " dB", fades(track.fade_in_ms, track.fade_out_ms))}</p>
        </div>;
      })}
    </details>}
    {!!video?.overlays?.length && <details>
      <summary>Text overlays · {video.overlays.length}</summary>
      {video.overlays.map((o, i) => <div className="inspect-cue" key={i}>
        <div className="inspect-head">
          <strong>Text · “{o.text}”</strong>
          {seek(o.start_ms, "text " + (i + 1))}
        </div>
        <p>Output {range(o.start_ms, o.end_ms)}</p>
      </div>)}
    </details>}
  </section>;
}
