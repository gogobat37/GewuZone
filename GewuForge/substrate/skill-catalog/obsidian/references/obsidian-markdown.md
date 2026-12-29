# Wikilink-Enhanced Markdown Reference

Create and edit valid knowledge-vault Markdown cards. Vault Markdown extends standard CommonMark and GFM tables with internal wikilinks, embeds, callouts, YAML frontmatter properties, inline tags, and highlights.

## When to Use

- Creating or modifying knowledge-vault Markdown cards (`.md` files)
- Implementing internal wikilinks, heading links, and block references
- Adding embeds (`![[...]]`) for notes, images, PDFs, or sections
- Formatting callout blocks (`> [!note]`, `> [!abstract]`, `> [!warning]`)
- Structuring note frontmatter and properties (YAML)
- Managing inline or nested tags (`#tag/subtag`)

## Workflow: Creating a Vault Markdown Card

1. Add flat YAML frontmatter properties (`title`, `tags`, `aliases`) at the top of the file.
2. Write content using standard Markdown for structure, plus vault wikilink and callout syntax.
3. Link related cards using wikilinks (`[[Card Name]]` or `[[Card Name|Natural Phrase]]`) for internal connections, or standard Markdown links (`[text](url)`) for external URLs only.
4. Embed content from other notes or media assets using `![[embed]]` or relative Markdown image syntax.
5. Add callouts for key summaries or warnings using `> [!type]` syntax.

## Internal Links (Wikilinks)

- `[[Note Name]]` - Link to note
- `[[Note Name|Display Text]]` - Custom display text
- `[[Note Name#Heading]]` - Link to heading or slice anchor
- `[[Note Name#^block-id]]` - Link to block
- `[[#Heading in same note]]` - Same-note heading link

Define a block ID by appending `^block-id` to any paragraph:

```markdown
This paragraph can be linked to. ^my-block-id
```

## Embeds

Prefix any wikilink with `!` to embed its content inline:

- `![[Note Name]]` - Embed full note
- `![[Note Name#Heading]]` - Embed section
- `![[image.png]]` - Embed image
- `![[image.png|300]]` - Embed image with specific width
- `![[document.pdf#page=3]]` - Embed PDF page

## Callouts

Basic callout syntax:

```markdown
> [!note]
> Basic callout.

> [!warning] Custom Title
> Callout with a custom title.

> [!faq]- Collapsed by default
> Foldable callout (- collapsed, + expanded).
```

Common callout types: `note`, `tip`, `warning`, `info`, `example`, `quote`, `bug`, `danger`, `success`, `failure`, `question`, `abstract`, `todo`.

## Properties (Frontmatter)

YAML frontmatter at the very top of the file:

```yaml
---
title: My Note
date: 2026-01-15
tags:
  - project
  - active
aliases:
  - Alternative Name
---
```

## Extended Inline Formatting

- Highlights: `==Highlighted text==`
- Math (LaTeX): Inline `$e^{i\pi} + 1 = 0$` or block `$$\frac{a}{b} = c$$`
- Footnotes: `[^1]` with footnote definition `[^1]: Footnote content.`

## Gotchas

- Wikilinks vs External links: Always use `[[Note Name]]` for internal vault cards so rename self-healing tracks file renames; use `[text](url)` for external web URLs.
- Callouts: Ensure each line of the callout body starts with `>` to avoid breaking the block.
- Frontmatter: Must start on the very first line of the file with `---` and close with `---`.
