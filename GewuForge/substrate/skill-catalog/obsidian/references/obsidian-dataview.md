# Metadata Query Language (DQL) Reference

Create and edit live queries over indexed vault metadata using `dataview` DQL codeblocks, inline DQL, and `dataviewjs` scripts. The query engine is read-only for display and aggregation.

## When to Use

- Writing `dataview` DQL queries (`TABLE`, `LIST`, `TASK`, `CALENDAR`) inside Markdown notes
- Embedding single computed values inline with `` `= expression` `` or `` `$= js_expression` ``
- Writing `dataviewjs` scripts using the `dv` API for custom tables, lists, aggregations, or views
- Annotating notes with inline fields (`[key:: value]`, `(key:: value)`) alongside YAML frontmatter
- Querying implicit file metadata (`file.tags`, `file.inlinks`, `file.outlinks`, `file.tasks`, `file.ctime`, `file.mtime`)

## Metadata Indexing

Queries inspect **indexed data**: YAML frontmatter, inline fields, tags, links, and list/task items. Arbitrary body paragraphs are not indexed.

- **YAML Frontmatter**: Standard `---` block at top of note (`status: active`, `rating: 8`).
- **Inline Fields**:
  - `[key:: value]` — renders both key and value inline
  - `(key:: value)` — hides the key and renders only the value
  - `Key:: value` — full-line inline field
- **Implicit Page Fields (`file.*`)**:
  - Identity & paths: `file.name`, `file.folder`, `file.path`, `file.ext`, `file.link`, `file.aliases`, `file.size`, `file.starred`
  - Dates: `file.ctime` / `file.cday`, `file.mtime` / `file.mday`, `file.day`
  - Graph & tags: `file.tags`, `file.etags`, `file.inlinks`, `file.outlinks`
  - Content & raw metadata: `file.tasks`, `file.lists`, `file.frontmatter`

## DQL Query Structure & Types

```dataview
<QUERY-TYPE> [WITHOUT ID] <fields>
FROM <source>
WHERE <condition>
FLATTEN <array_or_expr> AS <alias>
GROUP BY <field_or_expr> [AS <name>]
SORT <field> [ASC|DESC]
LIMIT <N>
```

### Four Query Types

1. **`TABLE [WITHOUT ID] col1 AS "Header", col2`**: Tabular view of page-level fields/expressions.
2. **`LIST [WITHOUT ID] [expr]`**: Bullet list of matching page links (or group keys) plus at most one optional expression.
3. **`TASK`**: Task list operating at the `file.tasks` level (`completed`, `text`, `tags`, `section`, `due`).
4. **`CALENDAR <date_expr>`**: Monthly calendar plotting dots on `<date_expr>`.

## Data Commands

Commands execute **in the exact order written**:
- **`FROM <source>`**: `#tag`, `"Folder"`, `"path/to/note"`, `[[Target]]`, `outgoing([[Target]])`, combined with `AND`, `OR`, `-`.
- **`WHERE <clause>`**: Filters rows (equality uses single `=`, e.g. `WHERE status = "active" AND !completed`).
- **`SORT <field> [ASC|DESC], ...`**: Multi-key sort.
- **`GROUP BY <field_or_expr> [AS <name>]`**: Produces one row per unique key with `key` and `rows` array.
- **`FLATTEN <expr> [AS <alias>]`**: Unpacks an array into one row per element.
- **`LIMIT <N>`**: Caps rows at the current pipeline stage (put `SORT` before `LIMIT` to get top-N).

## Inline DQL & Script Queries

### Inline DQL

- `` `= this.file.mtime` ``
- `` `= [[Project Hub]].deadline - date(today)` ``
- `` `= choice(this.status = "done", "Complete", "In Progress")` ``

### Script Block (`dataviewjs`)

```dataviewjs
const pages = dv.pages('#books and -#books/finished')
  .where(p => p.rating >= 7)
  .sort(p => p.rating, 'desc');

dv.table(
  ["Book", "Genre", "Rating"],
  pages.map(p => [p.file.link, p.genre, p.rating])
);
```

## Common DQL Functions

- **Constructors**: `date(any)`, `dur(any)`, `list(...)`, `object(k, v, ...)`, `number(str)`, `string(any)`, `link(path, [display])`, `embed(link)`, `elink(url, [display])`, `typeof(any)`
- **Numeric**: `round(n, [digits])`, `trunc(n)`, `floor(n)`, `ceil(n)`, `min(...)`, `max(...)`, `sum(arr)`, `product(arr)`, `average(arr)`
- **Collections**: `contains(c, v)`, `icontains(c, v)`, `econtains(c, v)`, `length(c)`, `nonnull(arr)`, `firstvalue(arr)`, `filter(arr, fn)`, `map(arr, fn)`, `flat(arr, [depth])`, `unique(arr)`, `sort(arr)`, `reverse(arr)`, `join(arr, [delim])`, `slice(arr, start, [end])`, `all(arr, [fn])`, `any(arr, [fn])`, `none(arr, [fn])`
- **Strings**: `lower(s)`, `upper(s)`, `replace(s, pat, rep)`, `regexreplace(s, pat, rep)`, `regextest(pat, s)`, `regexmatch(pat, s)`, `split(s, delim, [limit])`, `startswith(s, pre)`, `endswith(s, suf)`, `substring(s, start, [end])`, `truncate(s, len, [suffix])`
- **Utility**: `default(field, fallback)`, `choice(cond, a, b)`, `striptime(date)`, `dateformat(date, fmt)`, `durationformat(dur, fmt)`, `display(v)`, `meta(link)`

## Gotchas

- **Equality operator**: DQL uses `=` (not `==` as in `.base` formulas or JavaScript).
- **Folder quotes in JS**: `dv.pages('"folder"')` requires double quotes inside the string.
- **Date comparisons**: Compare `date` values directly before calling `dateformat()`.
- **Command order matters**: Always put `SORT` before `LIMIT` for top-N queries.
