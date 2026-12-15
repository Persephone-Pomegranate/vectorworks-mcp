"""A tiny stand-in for Vectorworks' `vs` module, for tests outside Vectorworks.
Only the calls the bridge and the tests use are implemented."""

import itertools

_ids = itertools.count(1)


class Handle:
    def __init__(self, obj=0):
        self.obj = obj or None

    def __eq__(self, other):
        return isinstance(other, Handle) and self.obj is other.obj

    def __ne__(self, other):
        return not self.__eq__(other)

    def __hash__(self):
        return id(self.obj)


NIL = Handle(0)


class _Obj:
    def __init__(self, type_n, layer=None, name="", cls="None", bbox=((0, 0), (0, 0))):
        self.uuid = "uuid-%d" % next(_ids)
        self.type_n, self.layer, self.name, self.cls, self.bbox = type_n, layer, name, cls, bbox
        self.selected = False
        self.children = []  # for layers


layers = []
classes = ["None", "Walls"]
active = {"layer": None, "class": "None", "last": None}
redraws = [0]


def reset():
    layers.clear()
    active.update(layer=None, last=None)
    Layer("Design Layer-1")
    Rect((0, 100), (200, 0))
    Rect((300, 50), (400, 0))
    Layer("Design Layer-1")


def _h(o):
    return Handle(o) if o is not None else NIL


def _all():
    for lay in layers:
        yield lay
        yield from lay.children


# --- layers
def Layer(name):
    for lay in layers:
        if lay.name == name:
            active["layer"] = lay
            return
    lay = _Obj(31, name=name)
    layers.append(lay)
    active["layer"] = lay


def FLayer():
    return _h(layers[0] if layers else None)


def NextLayer(h):
    i = layers.index(h.obj)
    return _h(layers[i + 1] if i + 1 < len(layers) else None)


def GetLayerByName(name):
    return _h(next((lay for lay in layers if lay.name == name), None))


def GetLName(h):
    return h.obj.name


def ActLayer():
    return _h(active["layer"])


def GetLVis(h):
    return 0


def GetObjectVariableInt(h, sel):
    return 1 if sel == 154 else 0


def FInLayer(h):
    return _h(h.obj.children[0] if h.obj.children else None)


def NextObj(h):
    kids = h.obj.layer.children
    i = kids.index(h.obj)
    return _h(kids[i + 1] if i + 1 < len(kids) else None)


# --- classes / document
def ClassNum():
    return len(classes)


def ClassList(i):
    return classes[i - 1]


def ActiveClass():
    return active["class"]


def GetFName():
    return "Test.vwx"


def GetVersion():
    return (30, 0, 0, 2)


def GetUnits():
    return (1, 1, 1, 25.4, "mm", " sq mm")


# --- objects
def Rect(p1, p2):
    lay = active["layer"]
    o = _Obj(3, layer=lay, cls=active["class"], bbox=(tuple(p1), tuple(p2)))
    lay.children.append(o)
    active["last"] = o


def LNewObj():
    return _h(active["last"])


def GetTypeN(h):
    return h.obj.type_n


def GetName(h):
    return h.obj.name


def SetName(h, name):
    h.obj.name = name


def GetClass(h):
    return h.obj.cls


def GetLayer(h):
    return _h(h.obj.layer)


def GetBBox(h):
    return h.obj.bbox


def Selected(h):
    return h.obj.selected


def SetSelect(h):
    h.obj.selected = True


def DSelectAll():
    for o in _all():
        o.selected = False


def DelObject(h):
    h.obj.layer.children.remove(h.obj)


def GetObjectUuid(h):
    return h.obj.uuid


def GetObjectByUuid(u):
    return _h(next((o for o in _all() if o.uuid == u), None))


def ReDrawAll():
    redraws[0] += 1


def Message(text):
    pass


def ClrMessage():
    pass


def AlrtDialog(text):
    raise RuntimeError("AlrtDialog: " + text)


# --- symbols + images (for the snapshot command)
symbols = {}
images = []


def BeginSym(name):
    sd = _Obj(16, name=name)
    symbols[name] = sd
    active["sym"] = sd


def Locus(x, y):
    o = _Obj(17)
    o.layer = active.get("sym")
    o.layer.children.append(o)


def EndSym():
    active["sym"] = None


def GetObject(name):
    return _h(symbols.get(name))


def FInSymDef(h):
    return _h(h.obj.children[0] if h.obj.children else None)


def CreateDuplicateObject(h, container):
    o = _Obj(h.obj.type_n, layer=container.obj, name=h.obj.name, cls=h.obj.cls, bbox=h.obj.bbox)
    container.obj.children.append(o)
    return _h(o)


def ResetObject(h):
    pass


def CreateImgFromSymbolN(name, width, height, margin, render, view, comp):
    sd = symbols.get(name)
    if sd is None or not sd.children:
        return NIL
    img = _Obj(14, name="img")
    img.size = (height, width)   # mimic VW 2025: width and height come out swapped
    images.append(img)
    return _h(img)


def ExportImageFile(h, path):
    import struct
    w, hgt = h.obj.size
    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">II", w, hgt))
    return True


_del_layer_child = DelObject


def DelObject(h):  # noqa: F811 - also handles symbols and images
    o = h.obj
    if o.type_n == 16:
        symbols.pop(o.name, None)
    elif o in images:
        images.remove(o)
    else:
        o.layer.children.remove(o)


def CreateLight(pXR, pYR, pZR, lightType, isOn, castShadow):
    """Creates a new light object. Definition: HANDLE = vs.CreateLight(pXR, pYR, pZR, lightType, isOn, castShadow)"""
    return NIL
