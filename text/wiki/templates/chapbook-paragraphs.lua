-- style/chapbook-paragraphs.lua (from md2pdf's templates/)
--
-- Puts each clip paragraph's lines where its margins say, on whichever
-- page they land. A paragraph is broken into lines at its own width
-- (\hsize, set by clippara in style/chapters.tex), but TeX doesn't know
-- yet which page a line will fall on, so it can't know which side is the
-- binding. So:
--   1. clippara calls chapbook.para(recto_shift, verso_shift) as the
--      paragraph starts: how far right of the page's text area its lines
--      should sit on a right-hand page, and on a left-hand page.
--   2. When TeX has broken the paragraph into lines, each line is tagged
--      with the shift it needs.
--   3. As each page is shipped out, its tagged lines are moved right by
--      the shift for that page's side (odd page numbers are right-hand).
-- Everything else on the page is left alone.
--
-- A paragraph with \clipparalines above it changes line by line: clippara
-- also calls chapbook.lines(...) with its settings at points from its
-- first line (0) to its last (1). A line's place between them is how
-- much of the paragraph's text (in glyphs) comes before it, the first
-- line being 0 and the last 1; md2pdf places #controlpoints the same way,
-- so one in mid-paragraph lands on the line its text falls on. If only
-- its line spacing changes, TeX breaks it as usual. If its margins change
-- too, line widths depend on where the lines break, which depends on
-- their widths, so it's broken a few times over until that settles
-- (break_line_by_line, below). Either way the breaking itself is TeX's,
-- with its usual settings. Then each line gets its own shift, and the
-- gap above it its own line spacing.
chapbook = {}

local HLIST, VLIST, GLUE = node.id("hlist"), node.id("vlist"), node.id("glue")
local GLYPH = node.id("glyph")
local LINE = 1                        -- hlist subtype: a line of a paragraph
local LINESKIP, BASELINESKIP = 1, 2   -- glue subtypes: the gap between lines
local MIN_WIDTH = tex.sp("0.1in")     -- narrowest line (md2pdf's MIN_WIDTH_IN)
local ATTR = luatexbase.new_attribute("chapbook@para")
local shifts = {}     -- {recto, verso} shifts; a tagged line holds an index
local current = nil   -- the paragraph being set

local function round(x)
  return math.floor(x + 0.5)
end

-- 1. a paragraph starts (shifts in scaled points)
function chapbook.para(recto, verso)
  shifts[#shifts + 1] = {recto, verso}
  current = {shift = #shifts}
end

-- ...and it changes line by line: spec is \clipparalines's text,
-- "place: spacing/inner/outer, ..." (without places, the points are
-- spread evenly); base is single spacing, step the paragraph's own
-- \baselineskip, odd / even where the text area starts on a right /
-- left page, paper the paper width (all scaled points)
function chapbook.lines(spec, base, step, odd, even, paper)
  local samples, placed = {}, true
  for item in spec:gmatch("[^,]+") do
    local u, rest = item:match("^%s*([%d.]+)%s*:(.*)$")
    if not u then rest, placed = item, false end
    local s, i, o = rest:match("^%s*([%d.]+)%s*/%s*(.-)%s*/%s*(.-)%s*$")
    if s then
      samples[#samples + 1] = {tonumber(s) * base, tex.sp(i), tex.sp(o),
                               u = u and tonumber(u)}
    end
  end
  for k, s in ipairs(samples) do
    if not placed then
      s.u = #samples > 1 and (k - 1) / (#samples - 1) or 0
    end
  end
  if #samples == 0 then
    texio.write_nl("chapbook: can't read \\clipparalines{" .. spec .. "}; "
                   .. "the paragraph keeps one setting")
    return
  end
  current = {samples = samples, step = step, odd = odd, even = even,
             paper = paper}
end

-- ...and ends
function chapbook.done()
  current = nil
end

-- 2. tag the lines of the current paragraph (one shift for all of them)
luatexbase.add_to_callback("post_linebreak_filter", function(head)
  if current and current.shift then
    for n in node.traverse_id(HLIST, head) do
      if n.subtype == LINE then
        node.set_attribute(n, ATTR, current.shift)
      end
    end
  end
  return true
end, "chapbook.tag_lines")

-- 2'. break a line-by-line paragraph

-- the settings {line step, inner, outer} at place u (0 = first line,
-- 1 = last), between the samples on either side
local function settings_at(samples, u)
  local m = #samples
  if m == 1 or u <= samples[1].u then return samples[1] end
  if u >= samples[m].u then return samples[m] end
  for j = 1, m - 1 do
    local a, b = samples[j], samples[j + 1]
    if u <= b.u then
      local f = b.u > a.u and (u - a.u) / (b.u - a.u) or 1
      return {a[1] + (b[1] - a[1]) * f, a[2] + (b[2] - a[2]) * f,
              a[3] + (b[3] - a[3]) * f}
    end
  end
  return samples[m]
end

-- each line's place: the share of the paragraph's glyphs before it,
-- with the first line at 0 and the last at 1
local function line_places(lines)
  local counts, total = {}, 0
  for l in node.traverse_id(HLIST, lines) do
    if l.subtype == LINE then
      local c = 0
      for _ in node.traverse_id(GLYPH, l.head) do c = c + 1 end
      counts[#counts + 1] = c
      total = total + c
    end
  end
  local places, before = {}, 0
  for k, c in ipairs(counts) do
    places[k] = total > 0 and before / total or 0
    before = before + c
  end
  if #places > 1 then places[#places] = 1 end
  if #places == 0 then places[1] = 0 end
  return places
end

-- line k's place, given the places the widths were worked out from (any
-- lines past those, should the last break come out longer, keep the
-- last one's, as \parshape does)
local function place_of(places, k)
  return places[math.min(k, #places)]
end

-- the line widths for lines at these places, as a \parshape (no
-- indents: lines are moved into place at shipout)
local function shape(p, places)
  local s = {}
  for k, u in ipairs(places) do
    local v = settings_at(p.samples, u)
    s[k] = {0, math.max(round(p.paper - v[2] - v[3]), MIN_WIDTH)}
  end
  return s
end

-- the line breaking settings for a line-by-line paragraph: just its line
-- widths. Everything else (\tolerance, \emergencystretch, \linepenalty,
-- hyphenation...) is TeX's own, as for any paragraph, so TeX keeps its
-- guarantee that lines fit. (Don't raise \linepenalty here: at 10000
-- every line costs 10^8 demerits, a paragraph of a dozen lines passes
-- TeX's ceiling of about 10^9, and TeX then takes it as having no good
-- breaks at all and lets lines run past the margin.)
local function break_params(parshape)
  return {parshape = parshape, prevgraf = 0}
end

-- whether a paragraph's lines are all one width (only its line spacing
-- changes), so TeX can break it as it would any paragraph
local function one_width(p)
  local a = p.samples[1]
  for _, s in ipairs(p.samples) do
    if s[2] ~= a[2] or s[3] ~= a[3] then return false end
  end
  return true
end

-- where the lines of a copy of the paragraph fall with these widths
-- (nil = all at \hsize)
local function trial(head, parshape)
  local lines = tex.linebreak(node.copy_list(head), break_params(parshape))
  local places = line_places(lines)
  node.flush_list(lines)
  return places
end

local function same(a, b)
  if #a ~= #b then return false end
  for k = 1, #a do
    if math.abs(a[k] - b[k]) > 1e-9 then return false end
  end
  return true
end

local function break_line_by_line(head, p)
  local places, lines
  if one_width(p) then
    -- every line is the paragraph's \hsize: TeX's own line breaking,
    -- untouched; the lines' places then only set their spacing
    lines = tex.linebreak(head, break_params(nil))
    places = line_places(lines)
  else
    -- find line places that their own widths give again (stopping after
    -- a few tries if they flip back and forth); TeX breaks the lines to
    -- the widths given, so they fit whatever the places
    places = trial(head, nil)
    for _ = 1, 8 do
      local again = trial(head, shape(p, places))
      if same(again, places) then break end
      places = again
    end
    lines = tex.linebreak(head, break_params(shape(p, places)))
  end
  -- give each line its shift, and the gap above each line after the
  -- first its line spacing (the first keeps the paragraph's own)
  local k, last = 0, nil
  for item in node.traverse(lines) do
    if item.id == HLIST and item.subtype == LINE then
      k = k + 1
      last = item
      local v = settings_at(p.samples, place_of(places, k))
      shifts[#shifts + 1] = {round(v[2] - p.odd), round(v[3] - p.even)}
      node.set_attribute(item, ATTR, #shifts)
    elseif item.id == GLUE and k > 0
        and (item.subtype == BASELINESKIP or item.subtype == LINESKIP) then
      local v = settings_at(p.samples, place_of(places, k + 1))
      item.width = item.width + round(v[1] - p.step)
    end
  end
  -- leave the page's list as TeX's own line breaking would
  pcall(function()
    local nest = tex.nest[tex.nest.ptr]
    if last then nest.prevdepth = last.depth end
    nest.prevgraf = k
  end)
  return lines
end

luatexbase.add_to_callback("linebreak_filter", function(head, is_display)
  if current and current.samples then
    return break_line_by_line(head, current)
  end
  return true   -- not a list: TeX breaks the paragraph as usual
end, "chapbook.line_by_line")

-- 3. move tagged lines on a page about to be shipped out
local function place(head, recto)
  for n in node.traverse(head) do
    if n.id == HLIST or n.id == VLIST then
      local k = n.id == HLIST and node.has_attribute(n, ATTR)
      if k and shifts[k] then
        n.shift = recto and shifts[k][1] or shifts[k][2]
      elseif n.head then
        place(n.head, recto)
      end
    end
  end
end

function chapbook.ship(boxnum, page)
  local b = tex.getbox(boxnum)
  if b and b.head then
    place(b.head, page % 2 == 1)
  end
end
