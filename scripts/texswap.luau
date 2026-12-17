-- texswap.luau: the in-game part of the texture tool.
--   F9   show what the dot in the middle of the screen points at
--   F10  mark that object for a new texture (F10 on a marked one takes the mark off)
-- Marked objects are kept in scripts\.data\texswap.json; quit the game and run texswap_build.bat, which makes a
-- copy of each one's model with your picture and writes the swaps back. Next time you play, each swapped object
-- is hidden when you come near and its copy is put in exactly its place: other objects of that model stay as
-- they are. Delete this file to turn it all off (nothing in the game files is changed).
local KEY_SHOW, KEY_MARK = "F9", "F10"
local RANGE = 120.0      -- metres the picker ray reaches
local NEAR = 120.0       -- metres: swaps are made when you are this close
local FIND = 1.0         -- metres: how far from its spot a swapped object may be
local KINDS = { [1] = "person", [2] = "vehicle", [3] = "object" }

local function call(name, sig, ...)
    local r = table.pack(pcall(vise.native.call, name, sig, ...))
    if not r[1] then vise.log("texswap: " .. name .. " failed: " .. tostring(r[2])) return nil end
    return table.unpack(r, 2, r.n)
end
local function say(s) vise.log("texswap: " .. s) end

local requests = vise.storage.get("requests") or {}
local swaps = vise.storage.get("swaps") or {}
local shown = { string.format("texswap: %s shows, %s marks  (%d marked, %d swaps)", KEY_SHOW, KEY_MARK, #requests, #swaps) }
local picked = nil

-- ---- rays (the game's own functions, arguments read from its code) -----------------------------
local function ray(x1, y1, z1, x2, y2, z2, ignore)
    local test = call("SHAPETEST::START_EXPENSIVE_SYNCHRONOUS_SHAPE_TEST_LOS_PROBE", "v3,v3,i32,h,i32->i32", x1, y1, z1, x2, y2, z2, -1, ignore, 7)
    if not test then return nil end
    local hit, pos, normal, ent = buffer.create(32), buffer.create(32), buffer.create(32), buffer.create(32)
    call("SHAPETEST::GET_SHAPE_TEST_RESULT", "i32,buf,buf,buf,buf,b->u32", test, hit, pos, normal, ent, false)
    if buffer.readu8(hit, 0) == 0 then return nil end
    local h = buffer.readstring(ent, 0, 16)
    return vise.native.handle_valid(h) and h or false, buffer.readf32(pos, 0), buffer.readf32(pos, 4), buffer.readf32(pos, 8)
end

local function model_of(h)
    local m = call("ENTITY::GET_ENTITY_MODEL", "h->u64", h)
    return m and string.upper(tostring(m)) or nil
end

local function delete(h)
    local b = buffer.create(16)
    buffer.writestring(b, 0, h)
    pcall(vise.native.call, "ENTITY::DELETE_ENTITY", "buf->", b)
end

-- ---- the picker ---------------------------------------------------------------------------------
local function pick()
    local ped = call("PLAYER::PLAYER_PED_ID", "->h")
    local cx, cy, cz = call("CAMERA::GET_FINAL_RENDERED_CAM_COORD", "->v3")
    local rx, _, rz = call("CAMERA::GET_FINAL_RENDERED_CAM_ROT", "i32->v3", 2)   -- radians on this game
    if not ped or not cx or not rx then return nil end
    local dx, dy, dz = -math.sin(rz) * math.cos(rx), math.cos(rz) * math.cos(rx), math.sin(rx)
    local h = ray(cx, cy, cz, cx + dx * RANGE, cy + dy * RANGE, cz + dz * RANGE, ped)
    if not h then return { what = h == false and "the world (no object)" or "nothing in range" } end
    local kind = call("ENTITY::GET_ENTITY_TYPE", "h->u32", h)
    local x, y, z = call("ENTITY::GET_ENTITY_COORDS", "h,b->v3", h, false)
    local ax, ay, az = call("ENTITY::GET_ENTITY_ROTATION", "h,i32->v3", h, 2)
    return { h = h, kind = kind, model = model_of(h), at = { x, y, z }, rot = { ax, ay, az },
             what = (KINDS[kind or 0] or "thing") .. ", model " .. tostring(model_of(h)) }
end

local function marked_index(p)
    for i, r in ipairs(requests) do
        if r.model == p.model and math.abs(r.at[1] - p.at[1]) < 0.5 and math.abs(r.at[2] - p.at[2]) < 0.5 then return i end
    end
    return nil
end

local function show_pick(p)
    shown = { p.what }
    if p.at then
        table.insert(shown, string.format("at %.2f, %.2f, %.2f", p.at[1], p.at[2], p.at[3]))
        table.insert(shown, marked_index(p) and "MARKED (F10 again to take the mark off)" or ("F10 marks it for a new texture"))
    end
end

-- ---- applying the swaps -------------------------------------------------------------------------
-- A placed (map) object is found like the picker finds it: short rays through its spot, keeping the hit of its model.
local function find_original(s, ped)
    local x, y, z = s.at[1], s.at[2], s.at[3]
    local probes = {
        { x, y, z + 3, x, y, z - 1 }, { x + 2, y, z + 0.6, x - 2, y, z + 0.6 }, { x, y + 2, z + 0.6, x, y - 2, z + 0.6 },
        { x + 2, y, z + 1.5, x - 2, y, z + 1.5 }, { x, y + 2, z + 1.5, x, y - 2, z + 1.5 },
    }
    for _, p in ipairs(probes) do
        local h = ray(p[1], p[2], p[3], p[4], p[5], p[6], ped)
        if h and model_of(h) == s.model then
            local ox, oy = call("ENTITY::GET_ENTITY_COORDS", "h,b->v3", h, false)
            if ox and math.abs(ox - x) < FIND and math.abs(oy - y) < FIND then return h end
        end
    end
    return nil
end

local function find_copy(s)
    local h = call("OBJECT::GET_CLOSEST_OBJECT_OF_TYPE", "v3,f32,u64,b,b->h", s.at[1], s.at[2], s.at[3], 3.0, s.copyKey, false, false)
    if h and vise.native.handle_valid(h) then return h end
    return nil
end

for _, s in ipairs(swaps) do
    s.copyKey = vise.mm3_64(s.copy)
    s.state = "far"
end

local function update_swaps(ped, px, py)
    for _, s in ipairs(swaps) do
        local d = math.sqrt((px - s.at[1]) ^ 2 + (py - s.at[2]) ^ 2)
        if d > NEAR then
            if s.state ~= "far" then
                local c = find_copy(s)
                if c then delete(c) end
                s.state = "far"
            end
        else
            if s.state == "far" or s.state == "asked" then
                local o = find_original(s, ped)
                if o then
                    call("ENTITY::SET_ENTITY_VISIBLE", "h,b->", o, false)
                    call("ENTITY::SET_ENTITY_COLLISION", "h,b,b,b->", o, false, false, false)
                end
            end
            if s.state == "far" then
                local ok = call("VISE::_CREATE_OBJECT", "u64,v3,b->i32", s.copyKey, s.at[1], s.at[2], s.at[3], false)
                s.state, s.wait = (ok == 1) and "asked" or "far", 0
                if ok ~= 1 then say(s.copy .. ": the game did not take the spawn request") end
            elseif s.state == "asked" then
                s.wait += 1
                local c = find_copy(s)
                if c then
                    call("ENTITY::SET_ENTITY_COORDS_NO_OFFSET", "h,v3,b,b,b,f32->", c, s.at[1], s.at[2], s.at[3], false, false, false, 0.0)
                    call("ENTITY::SET_ENTITY_ROTATION", "h,v3,i32,b->", c, s.rot[1], s.rot[2], s.rot[3], 2, true)
                    call("0x294E68AB82610485", "h,b->", c, true)   -- FREEZE_ENTITY_POSITION (by hash: the name maps to another native)
                    s.state = "placed"
                    say(string.format("%s: in place at %.2f, %.2f, %.2f", s.copy, s.at[1], s.at[2], s.at[3]))
                elseif s.wait > 15 then
                    s.state = "far"   -- ask again
                end
            end
        end
    end
end

-- ---- each tick ----------------------------------------------------------------------------------
local t = 0
vise.on_tick(function(dt)
    if not vise.native.available() then return end
    if vise.input.just_pressed(KEY_SHOW) then
        picked = pick()
        if picked then show_pick(picked) end
    elseif vise.input.just_pressed(KEY_MARK) then
        picked = pick()
        if not picked or not picked.at then shown = { "nothing to mark there" }
        elseif picked.kind ~= 3 then shown = { picked.what, "only objects can be marked for now (not people or vehicles)" }
        else
            local i = marked_index(picked)
            if i then table.remove(requests, i) else
                table.insert(requests, { model = picked.model, at = picked.at, rot = picked.rot })
            end
            vise.storage.set("requests", requests)
            show_pick(picked)
            say((i and "unmarked " or "marked ") .. picked.what .. string.format(" at %.2f, %.2f, %.2f (%d marked)", picked.at[1], picked.at[2], picked.at[3], #requests))
        end
    end
    t += dt
    if t < 1 then return end
    t = 0
    local ped = call("PLAYER::PLAYER_PED_ID", "->h")
    if not ped or not vise.native.handle_valid(ped) then return end
    local px, py = call("ENTITY::GET_ENTITY_COORDS", "h,b->v3", ped, false)
    if px then update_swaps(ped, px, py) end
end)

vise.ui.on_hud(function()
    local w, h = vise.ui.viewport_size()
    if not w then return end
    vise.ui.draw_rect(w / 2 - 3, h / 2 - 3, 6, 6, 1, 1, 1, 0.9, 3)
    vise.ui.draw_rect(w / 2 - 1.5, h / 2 - 1.5, 3, 3, 0, 0, 0, 1, 2)
    for i, line in ipairs(shown) do vise.ui.draw_text(w / 2 + 14, h / 2 + 10 + (i - 1) * 16, line, 1, 1, 1, 1) end
end)

vise.on_unload(function(_reason)
    for _, s in ipairs(swaps) do
        if s.state ~= "far" then local c = find_copy(s) if c then delete(c) end end
    end
end)
