-- Relative links point at files that are not in a PDF; keep their text.
function Link(el)
  if el.target:match("^https?://") or el.target:match("^#") then return el end
  return el.content
end
function Image(el) return el end
