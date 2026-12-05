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
--      with that paragraph's number.
--   3. As each page is shipped out, its tagged lines are moved right by
--      the shift for that page's side (odd page numbers are right-hand).
-- Everything else on the page is left alone.
chapbook = {}

local HLIST, VLIST = node.id("hlist"), node.id("vlist")
local LINE = 1   -- hlist subtype: a line of a paragraph
local ATTR = luatexbase.new_attribute("chapbook@para")
local shifts, current = {}, nil

-- 1. a paragraph starts (shifts in scaled points)
function chapbook.para(recto, verso)
  shifts[#shifts + 1] = {recto, verso}
  current = #shifts
end

-- ...and ends
function chapbook.done()
  current = nil
end

-- 2. tag the lines of the current paragraph
luatexbase.add_to_callback("post_linebreak_filter", function(head)
  if current then
    for n in node.traverse_id(HLIST, head) do
      if n.subtype == LINE then
        node.set_attribute(n, ATTR, current)
      end
    end
  end
  return true
end, "chapbook.tag_lines")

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
