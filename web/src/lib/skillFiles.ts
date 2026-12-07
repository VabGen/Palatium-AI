/**
 * Skill folder file tree.
 *
 * A skill is a directory (`SKILL.md`, `reference.md`, `modules/*.md`…), so the detail view
 * shows the folder the way kimi.ai does: entry files first, folders after. This is pure
 * display logic — the list itself always comes from the backend, never from the browser.
 */

export type SkillFileEntry = { path: string; size: number };

export type SkillFileNode =
  | { kind: 'file'; name: string; path: string }
  | { kind: 'dir'; name: string; path: string; children: SkillFileNode[] };

type DirBucket = {
  files: { name: string; path: string }[];
  dirs: Map<string, DirBucket>;
};

/** Entry files lead the tree; everything else keeps alphabetical order. */
const ROOT_PRIORITY: Record<string, number> = { 'SKILL.md': 0, 'reference.md': 1 };

function bucketOrder(name: string): number {
  return ROOT_PRIORITY[name] ?? Number.MAX_SAFE_INTEGER;
}

function renderBucket(bucket: DirBucket, prefix: string): SkillFileNode[] {
  const files = [...bucket.files].sort(
    (a, b) => bucketOrder(a.name) - bucketOrder(b.name) || a.name.localeCompare(b.name)
  );
  const dirs = [...bucket.dirs.entries()].sort(([a], [b]) => a.localeCompare(b));
  return [
    ...files.map<SkillFileNode>(({ name, path }) => ({ kind: 'file', name, path })),
    ...dirs.map<SkillFileNode>(([name, child]) => ({
      kind: 'dir',
      name,
      path: prefix ? `${prefix}/${name}` : name,
      children: renderBucket(child, prefix ? `${prefix}/${name}` : name),
    })),
  ];
}

/** Flat POSIX paths → folder tree; duplicates and empty segments are ignored. */
export function buildSkillTree(files: readonly SkillFileEntry[]): SkillFileNode[] {
  const root: DirBucket = { files: [], dirs: new Map() };
  const seen = new Set<string>();
  for (const file of files) {
    const parts = file.path.split('/').filter(Boolean);
    if (parts.length === 0) continue;
    const path = parts.join('/');
    if (seen.has(path)) continue;
    seen.add(path);
    let dir = root;
    for (const part of parts.slice(0, -1)) {
      let next = dir.dirs.get(part);
      if (!next) {
        next = { files: [], dirs: new Map() };
        dir.dirs.set(part, next);
      }
      dir = next;
    }
    dir.files.push({ name: parts[parts.length - 1]!, path });
  }
  return renderBucket(root, '');
}

/** `modules/company-overview.md` → `company-overview.md` (toolbar title). */
export function skillFileName(path: string): string {
  const parts = path.split('/').filter(Boolean);
  return parts[parts.length - 1] ?? path;
}
