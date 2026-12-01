# Source Paste

Obsidian plugin that preserves backlinks when you paste.

Chrome attaches a private pasteboard flavor — `org.chromium.source-url` —
to every copy, holding the URL of the page it came from. Nothing normally
reads it. This plugin does: on paste it converts the clipboard HTML to
markdown exactly the way Obsidian would, then appends a citation:

```markdown
The giant Og appears in [comparative mythology](https://en.wikipedia.org/wiki/Og) …

> source: [en.wikipedia.org](https://en.wikipedia.org/wiki/Comparative_mythology)
```

## How it works

- Electron's `clipboard.readBuffer(format)` passes the format string
  straight through as an `NSPasteboardType` on macOS, so the plugin can
  read Chrome's private flavor directly from the renderer — no helper
  process.
- The paste itself is re-implemented: the plugin `preventDefault()`s the
  `editor-paste` event, runs `htmlToMarkdown()` (the same Turndown wrapper
  Obsidian uses internally) on the `text/html` flavor, appends the rendered
  citation template, and inserts the result.
- Copies that carry no source URL (any non-Chrome app, or Chrome address-bar
  copies with "skip bare URLs" on) fall through to Obsidian's normal paste
  untouched. Image-only pastes are left alone.

## Install

Copy or symlink this directory into your vault, then enable it in
Settings → Community plugins:

```bash
ln -s "$PWD" "<your-vault>/.obsidian/plugins/source-paste"
```

(For development, symlink into a throwaway vault and toggle the plugin
off/on — or use the Hot Reload plugin — after editing `main.js`. There is
no build step; it's plain CommonJS.)

## Settings

- **Append on every paste** — rewrite every ⌘V that carries a source URL.
  Turn off to only cite via the **Paste with source link** command
  (bindable to a hotkey; ⌘⇧V is already taken by "paste as plain text").
- **Citation style** — presets:
  - *Minimal toggle* (default): a custom `[!source]-` foldable callout,
    de-boxed by the plugin's `styles.css` into a bare muted line —
    collapsed by default, Notion-toggle style. Expanding reveals the URL.
  - *Collapsible dropdown*: a standard `[!quote]-` callout box.
  - *Plain quote line*, *Dataview field* (`source:: {url}`), or a custom
    template.
- **Citation template** — placeholders: `{url}`, `{host}`, `{date}`;
  `\n` for newlines. Editing it switches the style to Custom.
- **Skip bare URLs** — don't cite when the copied text *is* the URL.

## Caveats

- **Chrome-only source.** `org.chromium.source-url` is written by
  Chromium-based browsers (Chrome, Arc, Edge, Brave…). Safari and Firefox
  don't expose an equivalent plain flavor — Safari buries the URL inside
  its binary `com.apple.webarchive` plist, which would need parsing
  (possible future work). Non-browser copies simply paste normally.
- **Undocumented flavor.** Chrome could rename or drop it; the plugin fails
  soft (normal paste) if it does.
- **macOS only as written.** On Windows/Linux Chromium registers the format
  under different names; `isDesktopOnly` is set and the readBuffer call is
  wrapped in try/catch, so elsewhere it degrades to a normal paste.

## Companion script

`../clipboard1.py` (pbdump) dumps every item and flavor on the macOS
pasteboard — useful for checking what a given app actually puts on the
clipboard.
