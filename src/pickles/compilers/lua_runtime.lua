-- Runtime support for programs compiled by the pickles Lua target (Lua 5.3+).
-- Compiled files embed this; the compiler wraps it as `local __pk = (function() ... end)()`.
--
-- Integers are Lua integers wrapped to 32 bits (every pickles number is an i32).
-- A list is a table {n = length, ...} so it may hold `nil` (pickles' `void`).
-- A class is a table; an instance is a table whose metatable is its class.

local M = {}

-- Output goes through `__pk_write` when a host program defines one (tests do).
local write = rawget(_G, "__pk_write") or io.write

local function raise(kind, message)
  error(kind .. ": " .. message, 3)
end

local List = {}
local Range = {}

local function is_class(v)
  return type(v) == "table" and rawget(v, "__is_class") == true
end

local function is_instance(v)
  local mt = type(v) == "table" and getmetatable(v)
  return mt and rawget(mt, "__is_class") == true
end

local function type_label(v)
  local t = type(v)
  if v == nil then return "void" end
  if t == "number" then return "i32" end
  if t == "string" then return "str" end
  if t == "boolean" then return "bool" end
  if t == "function" then return "function" end
  if getmetatable(v) == List then return "list" end
  if getmetatable(v) == Range then return "range" end
  if is_class(v) then return "class" end
  if is_instance(v) then return getmetatable(v).__name end
  local mt = getmetatable(v)
  if mt and rawget(mt, "__module") then return "module" end
  return t
end

-- ------------------------------------------------------------------ numbers

local function wrap(x)
  return ((x + 0x80000000) & 0xFFFFFFFF) - 0x80000000
end
M.wrap = wrap

local function trunc_div(a, b)
  local q = a // b
  if q < 0 and q * b ~= a then q = q + 1 end
  return q
end

function M.div(a, b)
  if b == 0 then raise("ZeroDivisionError", "Division by zero") end
  return wrap(trunc_div(a, b))
end

function M.mod(a, b)
  if b == 0 then raise("ZeroDivisionError", "Division by zero") end
  return wrap(a - b * trunc_div(a, b))
end

-- `+` is numbers or strings; the compiler inlines it when it knows it is a number.
function M.add(a, b)
  local ta, tb = type(a), type(b)
  if ta == "number" and tb == "number" then return wrap(a + b) end
  if ta == "string" and tb == "string" then return a .. b end
  raise("TypeError", "Unsupported operand types for +: '" .. type_label(a) .. "' and '" .. type_label(b) .. "'")
end

-- ----------------------------------------------------------------- display

local escapes = { ['"'] = '\\"', ["\\"] = "\\\\", ["\n"] = "\\n", ["\r"] = "\\r",
                  ["\t"] = "\\t", ["\b"] = "\\b", ["\f"] = "\\f" }

local function quote(s)
  return '"' .. s:gsub('[%c"\\]', function(c)
    return escapes[c] or string.format("\\u%04x", c:byte())
  end) .. '"'
end

local function range_values(r)
  local count
  if r.step > 0 then count = (r.stop - r.start + r.step - 1) // r.step
  else count = (r.start - r.stop - r.step - 1) // (-r.step) end
  return count > 0 and count or 0
end

local display

local function inspect(v)
  if type(v) == "string" then return quote(v) end
  return display(v)
end

function display(v)
  local t = type(v)
  if v == nil then return "undefined" end
  if t == "boolean" then return v and "true" or "false" end
  if t == "number" then return string.format("%d", v) end
  if t == "string" then return v end
  if t == "function" then return "<function>" end
  local mt = getmetatable(v)
  if mt == List then
    local parts = {}
    for i = 1, v.n do parts[i] = inspect(v[i]) end
    return "[" .. table.concat(parts, ", ") .. "]"
  end
  if mt == Range then
    if v.step == 1 then return "range(" .. v.start .. ", " .. v.stop .. ")" end
    return "range(" .. v.start .. ", " .. v.stop .. ", " .. v.step .. ")"
  end
  if mt and rawget(mt, "__module") then return "<module " .. mt.__module .. ">" end
  if is_class(v) then return "<class " .. v.__name .. ">" end
  if is_instance(v) then return "<" .. mt.__name .. " instance>" end
  return tostring(v)
end

M.display = display
M.str = display

function M.print(...)
  local parts = {}
  for i = 1, select("#", ...) do parts[i] = display((select(i, ...))) end
  write(table.concat(parts, " ") .. "\n")
end

-- ------------------------------------------------------------------- truth

function M.truthy(v)
  local t = type(v)
  if v == nil then return false end
  if t == "boolean" then return v end
  if t == "number" then return v ~= 0 end
  if t == "string" then return v ~= "" end
  local mt = getmetatable(v)
  if mt == List then return v.n > 0 end
  if mt == Range then return range_values(v) > 0 end
  return true
end

-- -------------------------------------------------------------------- lists

List.__eq = function(a, b)
  if a.n ~= b.n then return false end
  for i = 1, a.n do
    if a[i] ~= b[i] then return false end
  end
  return true
end

function M.list(items)
  return setmetatable(items, List)
end

local function expect_list(v, fn)
  if getmetatable(v) ~= List then
    raise("TypeError", fn .. "() takes a list, got '" .. type_label(v) .. "'")
  end
  return v
end

function M.push(xs, value)
  expect_list(xs, "push")
  xs.n = xs.n + 1
  xs[xs.n] = value
end

function M.pop(xs)
  expect_list(xs, "pop")
  if xs.n == 0 then raise("IndexError", "pop() from an empty list") end
  local value = xs[xs.n]
  xs[xs.n] = nil
  xs.n = xs.n - 1
  return value
end

function M.range(...)
  local count = select("#", ...)
  local args = { ... }
  for i = 1, count do
    if type(args[i]) ~= "number" then
      raise("TypeError", "range() takes numbers, got '" .. type_label(args[i]) .. "'")
    end
  end
  local start, stop, step = 0, args[1], 1
  if count >= 2 then start, stop = args[1], args[2] end
  if count == 3 then step = args[3] end
  if step == 0 then raise("ValueError", "range() step must not be zero") end
  return setmetatable({ start = start, stop = stop, step = step }, Range)
end

-- ---------------------------------------------------- length, indexing, loops

local function char_count(s)
  return utf8.len(s) or #s
end

function M.len(v)
  local mt = getmetatable(v)
  if type(v) == "string" then return char_count(v) end
  if mt == List then return v.n end
  if mt == Range then return range_values(v) end
  raise("TypeError", "'" .. type_label(v) .. "' has no length")
end

local function resolve_index(i, length)
  if type(i) ~= "number" then
    raise("TypeError", "Indices must be numbers, got '" .. type_label(i) .. "'")
  end
  local j = i < 0 and i + length or i
  if j < 0 or j >= length then
    raise("IndexError", "Index " .. i .. " is out of range for length " .. length)
  end
  return j
end

function M.index(v, i)
  if getmetatable(v) == List then return v[resolve_index(i, v.n) + 1] end
  if type(v) == "string" then
    local j = resolve_index(i, char_count(v))
    local from = utf8.offset(v, j + 1) or (j + 1)
    local to = (utf8.offset(v, j + 2) or (#v + 1)) - 1
    return v:sub(from, to)
  end
  raise("TypeError", "'" .. type_label(v) .. "' does not support indexing")
end

function M.setindex(v, i, value)
  if getmetatable(v) ~= List then
    raise("TypeError", "'" .. type_label(v) .. "' does not support item assignment")
  end
  v[resolve_index(i, v.n) + 1] = value
end

-- `for x in v`: returns an iterator for Lua's generic `for`. The first value it
-- yields is a control value that is never nil (so a `void` item cannot end the loop).
function M.iter(v)
  local mt = getmetatable(v)
  if mt == List then
    local i = 0
    return function()  -- looks at v.n each time, so items pushed by the loop body are seen
      i = i + 1
      if i <= v.n then return i, v[i] end
    end
  end
  if type(v) == "string" then
    local pos = 1
    return function()
      if pos > #v then return nil end
      local nxt = utf8.offset(v, 2, pos) or (#v + 1)
      local ch = v:sub(pos, nxt - 1)
      pos = nxt
      return pos, ch
    end
  end
  if mt == Range then
    local i, count = 0, range_values(v)
    return function()
      if i < count then
        i = i + 1
        return i, v.start + (i - 1) * v.step
      end
    end
  end
  if is_instance(v) then
    local it = v
    if v.iter then
      it = v:iter()
      if not is_instance(it) then return M.iter(it) end
    end
    if not (it.has_next and it.next) then
      raise("IterationError", "'" .. type_label(v) .. "' is not iterable: it needs iter(), or has_next() and next()")
    end
    local i = 0
    return function()
      if it:has_next() then
        i = i + 1
        return i, it:next()
      end
    end
  end
  raise("IterationError", "'" .. type_label(v) .. "' is not iterable")
end

-- ------------------------------------------------------------------ classes

local function construct(cls, ...)
  local object = setmetatable({}, cls)
  local chain, c = {}, cls
  while c do
    table.insert(chain, 1, c)
    c = rawget(c, "__parent")
  end
  for _, klass in ipairs(chain) do  -- inherited fields first
    for _, field in ipairs(rawget(klass, "__fields")) do
      if field[2] then object[field[1]] = field[2]() end
    end
  end
  local init = cls.init
  if init then
    init(object, ...)
  elseif select("#", ...) > 0 then
    raise("ArgumentError", "'" .. cls.__name .. "' has no init method, but got " .. select("#", ...) .. " argument(s)")
  end
  return object
end

-- `fields` is a list of {name, default_thunk_or_nil}; methods are added by the caller.
function M.class(name, parent, fields)
  if parent ~= nil and not is_class(parent) then
    raise("ClassError", "'" .. display(parent) .. "' is not a class")
  end
  local cls = { __name = name, __parent = parent, __fields = fields, __is_class = true }
  cls.__index = cls
  return setmetatable(cls, { __index = parent, __call = construct })
end

-- ------------------------------------------------------------------ modules

-- What `use` hands back: names are read through getters, so they are never stale.
function M.module(name, getters)
  local mt = { __module = name }
  mt.__index = function(_, key)
    if type(key) == "string" and key:sub(1, 1) == "_" then
      raise("ModuleError", "'" .. key .. "' is private to module '" .. name .. "'")
    end
    local get = getters[key]
    if get == nil then
      raise("ModuleError", "Module '" .. name .. "' has no member '" .. tostring(key) .. "'")
    end
    return get()
  end
  mt.__newindex = function(_, key)
    raise("AttributeError", "Cannot set attribute '" .. tostring(key) .. "' on 'module'")
  end
  return setmetatable({}, mt)
end

-- The command line as a pickles list: the script, then its arguments (like Python's argv).
function M.argv()
  local args, list = rawget(_G, "arg") or {}, { n = 0 }
  for i = 0, #args do
    list.n = list.n + 1
    list[list.n] = args[i]
  end
  return setmetatable(list, List)
end

return M
