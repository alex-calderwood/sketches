-- style/chapbook-leading.lua (from md2pdf's templates/): per-line leading
-- and per-page top offsets for interpolated chapters. plan entries:
-- {lines, baseline_pt, extra_top_pt}. Paragraph lines reach the vertical
-- list through append_to_vlist_filter (with loc == "post_linebreak") BEFORE
-- post_linebreak_filter runs, so everything happens here: count the
-- chapter's lines as they arrive, look up the page each falls on, set
-- that page's interline glue, and inflate a page-first line's height by
-- extra_top so its baseline sits lower (the page breaker follows).
-- The filter is registered only while a chapter needs it; elsewhere TeX
-- behaves natively.
chapbook = {}
local plan, cnt = nil, 0
local HLIST, VLIST, GLUE = node.id("hlist"), node.id("vlist"), node.id("glue")

local function page_for(n)
  local acc = 0
  for i = 1, #plan do
    acc = acc + plan[i][1]
    if n <= acc then
      return plan[i], n == acc - plan[i][1] + 1, n == acc
    end
  end
  return plan[#plan], false, false
end

local function filter(box, loc, prevdepth, mirrored)
  if box.id ~= HLIST and box.id ~= VLIST then
    return box, prevdepth
  end
  local bs = tex.baselineskip.width
  if plan and loc == "post_linebreak" and box.id == HLIST then
    cnt = cnt + 1
    local pg, first, last = page_for(cnt)
    bs = math.floor(pg[2] * 65536)
    local extra = pg[3] or 0
    if first and extra > 0 then
      local target = tex.topskip.width + math.floor(extra * 65536)
      if box.height < target then box.height = target end
    end
    if last then
      -- force the page break exactly at the planned boundary, so
      -- raggedbottom/penalty tie-breaking can never drift it by a line
      local pen = node.new("penalty")
      pen.penalty = -10000
      pen.prev, box.next = box, pen
    end
  end
  local head = box
  if prevdepth > -65536000 then
    local d = bs - prevdepth - box.height
    local g = node.new(GLUE)
    if d < tex.lineskiplimit then
      g.width, g.subtype = tex.lineskip.width, 1
    else
      g.width, g.subtype = d, 2
    end
    g.next, box.prev = box, g
    head = g
  end
  return head, box.depth
end

function chapbook.start(p)
  plan, cnt = p, 0
  luatexbase.add_to_callback("append_to_vlist_filter", filter,
                             "chapbook.leading")
end

function chapbook.stop()
  plan = nil
  luatexbase.remove_from_callback("append_to_vlist_filter",
                                  "chapbook.leading")
end
