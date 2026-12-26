import {useEffect, useState} from "react";

export const projectLink = (project: string) => "#/projects/" + project;
export const reviewLink = (project: string, composition: string, version: number) =>
  projectLink(project) + "/compositions/" + composition + "/versions/" + version;

export type Route =
  | {area: "library" | "activity" | "settings"; music?: string}
  | {area: "projects"; project?: string; source?: string; originals?: boolean;
     composition?: string; version?: number; organize?: boolean}
  | {area: "missing"};

export function parseRoute(hash: string): Route {
  if (!hash || hash === "#/projects") return {area: "projects"};
  if (hash === "#/activity") return {area: "activity"};
  if (hash === "#/settings") return {area: "settings"};
  const library = /^#\/library(?:\/([a-f\d-]+))?$/.exec(hash);
  if (library) return {area:"library", music:library[1]};
  const path = /^#\/projects\/([a-f\d-]+)(?:\/(organize|originals(?:\/([a-f\d-]+))?|compositions\/([a-f\d-]+)\/versions\/([1-9]\d*)))?$/.exec(hash);
  if (!path) return {area:"missing"};
  return {area:"projects", project:path[1], organize:path[2]==="organize",
          originals:path[2]?.startsWith("originals"), source:path[3],
          composition:path[4], version:path[5] ? Number(path[5]) : undefined};
}

export function useRoute() {
  const [route, setRoute] = useState(() => parseRoute(location.hash));
  useEffect(() => {
    function changed() {
      setRoute(parseRoute(location.hash));
      window.scrollTo(0, 0);
      document.querySelector<HTMLElement>("#content")?.focus({preventScroll:true});
    }
    window.addEventListener("hashchange", changed);
    return () => window.removeEventListener("hashchange", changed);
  }, []);
  return route;
}
