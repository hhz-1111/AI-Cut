"""AmazingEngine `%SerializedFormat%@` 容器读取（剪映效果包 main.scene/material 等）。"""

import re
from pathlib import Path

MAGIC = b"%SerializedFormat%@\n"


def djb2(name: str) -> int:
    value = 5381
    for byte in name.encode("utf-8"):
        value = (value * 33 + byte) & 0xFFFFFFFF
    return value


def container(data: bytes) -> list[dict]:
    if not data.startswith(MAGIC):
        raise ValueError("不是 %SerializedFormat%@ 容器")
    version = int.from_bytes(data[0x14:0x18], "little")
    count = int.from_bytes(data[0x18:0x1C], "little")
    extra = int.from_bytes(data[0x1C:0x20], "little")
    base = 0x40 + count * 12 + extra
    records = []
    for index in range(count):
        offset = 0x40 + index * 12
        local_id = int.from_bytes(data[offset:offset + 4], "little")
        type_hash = int.from_bytes(data[offset + 4:offset + 8], "little")
        length = int.from_bytes(data[offset + 8:offset + 12], "little")
        records.append({"id": local_id, "type": type_hash,
                        "payload": data[base:base + length], "version": version})
        base += length
    return records


def build_dictionary(binary: Path) -> dict[int, str]:
    names = {}
    if not binary.is_file():
        return names
    data = binary.read_bytes()
    for match in re.finditer(rb"[\x20-\x7e]{3,64}", data):
        try:
            name = match.group().decode("ascii")
        except UnicodeDecodeError:
            continue
        if name and name[0].isalpha():
            names.setdefault(djb2(name), name)
    return names


def describe(path: Path, dictionary: dict[int, str]) -> None:
    data = path.read_bytes()
    records = container(data)
    print(path.name, "records", len(records), "version", records[0]["version"] if records else "?")
    for record in records[:12]:
        name = dictionary.get(record["type"], hex(record["type"]))
        print(" ", record["id"], name, len(record["payload"]),
              record["payload"][:24].hex())

TAGS = {
    0: "String", 1: "Int32", 2: "Object", 3: "Int64", 4: "Bool", 5: "Double",
    6: "Vec2", 7: "Vec3", 8: "Vec4", 12: "Rect", 13: "Color",
    31: "StringVector", 32: "LocalRef", 33: "ExternalRef", 34: "Vector",
    35: "Map", 36: "Guid",
}


def read_value(data: bytes, pos: int, limit=None):
    type_hash = int.from_bytes(data[pos:pos + 4], "little")
    tag = int.from_bytes(data[pos + 4:pos + 8], "little")
    pos += 8
    if tag == 0:
        length = int.from_bytes(data[pos:pos + 4], "little")
        pos += 4
        value = data[pos:pos + length].decode("utf-8", "replace")
        return value, pos + length
    if tag == 1:
        return int.from_bytes(data[pos:pos + 4], "little", signed=True), pos + 4
    if tag == 2:
        count = int.from_bytes(data[pos:pos + 4], "little")
        pos += 4
        fields = []
        for _ in range(count):
            field_hash = int.from_bytes(data[pos:pos + 4], "little")
            field_len = int.from_bytes(data[pos + 4:pos + 8], "little")
            pos += 8
            start = pos
            value, pos = read_value(data, pos, start + field_len if field_len else limit)
            fields.append((field_hash, value))
            if field_len and pos - start != field_len:
                pos = start + field_len
        return fields, pos
    if tag == 3:
        return int.from_bytes(data[pos:pos + 8], "little", signed=True), pos + 8
    if tag == 4:
        return bool(data[pos]), pos + 1
    if tag == 5:
        import struct
        return struct.unpack("<d", data[pos:pos + 8])[0], pos + 8
    if tag in (6, 7, 8):
        import struct
        count = {6: 2, 7: 3, 8: 4}[tag]
        value = struct.unpack("<" + "f" * count, data[pos:pos + 4 * count])
        return value, pos + 4 * count
    if tag in (12, 13):
        import struct
        value = struct.unpack("<4f", data[pos:pos + 16])
        return value, pos + 16
    if tag == 31:
        count = int.from_bytes(data[pos:pos + 4], "little")
        pos += 4
        values = []
        for _ in range(count):
            length = int.from_bytes(data[pos:pos + 4], "little")
            pos += 4
            values.append(data[pos:pos + length].decode("utf-8", "replace"))
            pos += length
        return values, pos
    if tag == 32:
        return ("local", int.from_bytes(data[pos:pos + 4], "little")), pos + 4
    if tag == 33:
        version = int.from_bytes(data[pos:pos + 4], "little")
        type_hash2 = int.from_bytes(data[pos + 4:pos + 8], "little")
        inner_tag = int.from_bytes(data[pos + 8:pos + 12], "little")
        pos += 12
        length = int.from_bytes(data[pos:pos + 4], "little")
        pos += 4
        uri = data[pos:pos + length].decode("utf-8", "replace")
        pos += length
        target = int.from_bytes(data[pos:pos + 4], "little")
        return ("external", version, type_hash2, inner_tag, uri, target), pos + 4
    if tag == 34:
        count = int.from_bytes(data[pos:pos + 4], "little")
        pos += 4
        values = []
        for _ in range(count):
            value, pos = read_value(data, pos)
            values.append(value)
        return values, pos
    if tag == 35:
        count = int.from_bytes(data[pos:pos + 4], "little")
        pos += 4
        values = {}
        for _ in range(count):
            key_len = int.from_bytes(data[pos:pos + 2], "little")
            pos += 2
            key = data[pos:pos + key_len].decode("utf-8", "replace")
            pos += key_len
            value, pos = read_value(data, pos)
            values[key] = value
        return values, pos
    if tag == 36:
        return data[pos:pos + 16].hex(), pos + 16
    if limit is not None and limit >= pos:
        return ("opaque", tag, limit - pos), limit
    raise ValueError("unknown tag %s at %s" % (tag, pos))


def parse_record(record: dict, names: dict[int, str]):
    data = record["payload"]
    type_hash = int.from_bytes(data[0:4], "little")
    version = int.from_bytes(data[4:8], "little")
    count = int.from_bytes(data[8:12], "little")
    pos = 12
    fields = []
    for _ in range(count):
        field_hash = int.from_bytes(data[pos:pos + 4], "little")
        field_len = int.from_bytes(data[pos + 4:pos + 8], "little")
        pos += 8
        start = pos
        value, pos = read_value(data, pos, start + field_len if field_len else len(data))
        fields.append((names.get(field_hash, hex(field_hash)), value))
        if field_len and pos - start != field_len:
            pos = start + field_len
    return names.get(type_hash, hex(type_hash)), version, fields
