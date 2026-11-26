import type { Recording } from "./api";

export type SortKey = "newest" | "oldest" | "longest" | "shortest";
export type StatusFilter = "all" | Recording["status"];
export type WhenFilter = "all" | "today" | "week" | "month";

export type LibraryView = {
  sort: SortKey;
  status: StatusFilter;
  when: WhenFilter;
  now?: Date;
};

function createdAt(recording: Recording): number {
  const time = new Date(recording.created_at).getTime();
  return Number.isNaN(time) ? 0 : time;
}

function withinWindow(recording: Recording, when: WhenFilter, now: Date): boolean {
  if (when === "all") return true;
  const time = createdAt(recording);
  if (time === 0) return false;
  if (when === "today") {
    const start = new Date(now);
    start.setHours(0, 0, 0, 0);
    return time >= start.getTime();
  }
  const days = when === "week" ? 7 : 30;
  return time >= now.getTime() - days * 24 * 60 * 60 * 1000;
}

function compareDuration(a: Recording, b: Recording, direction: 1 | -1): number {
  const left = a.duration_seconds;
  const right = b.duration_seconds;
  if (left == null && right == null) return createdAt(b) - createdAt(a);
  if (left == null) return 1;
  if (right == null) return -1;
  const diff = (left - right) * direction;
  return diff === 0 ? createdAt(b) - createdAt(a) : diff;
}

export function applyLibraryView(
  recordings: Recording[],
  view: LibraryView,
): Recording[] {
  const now = view.now ?? new Date();
  const filtered = recordings.filter((recording) => {
    if (view.status !== "all" && recording.status !== view.status) return false;
    return withinWindow(recording, view.when, now);
  });

  return filtered.sort((a, b) => {
    if (view.sort === "oldest") return createdAt(a) - createdAt(b);
    if (view.sort === "longest") return compareDuration(a, b, -1);
    if (view.sort === "shortest") return compareDuration(a, b, 1);
    return createdAt(b) - createdAt(a);
  });
}
