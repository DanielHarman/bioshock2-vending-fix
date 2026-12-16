#!/usr/bin/env python3
"""BioShock 2 (2010) vending machine sound fix - patcher.

DISCLAIMER: this was wholly developed with Claude, Anthropic's AI assistant.
Mistakes could have been made, so use it with caution. Shared because I thought
it was useful.

  python3 patch.py              install (asks first)
  python3 patch.py status       show the state of each file
  python3 patch.py uninstall    put the original files back

Options: --game PATH   game folder, if it isn't found automatically
         --no-hum      leave the level files alone (no Ammo Bandito idle hum)
         --yes         don't ask for confirmation
Needs Python 3.8+ and nothing else. See README.md.

How this file is organised:
  1. Files and checksums     what gets patched, and how versions are recognised
  2. Binary helpers          reading and writing the game's number formats
  3. Package                 the compressed container used by .U and .bsm files
  4. Patches                 one function per kind of file: bytes in, bytes out
  5. Installing              finding the game, backups, install and uninstall
  6. Command line
"""
import argparse
import hashlib
import os
import re
import shutil
import struct
import subprocess
import sys
import zlib
from pathlib import Path
from typing import NamedTuple


class FixError(Exception):
    """A problem to report to the user without a traceback."""


def require(condition, message):
    if not condition:
        raise FixError(message)


# ============================================================================
# 1. Files and checksums
# ============================================================================

PREFIX_MAP = 'SP/Content/Sounds_Windows/LocalizedPrefixMap.pmp'
SOUND_EVENTS = 'SP/Content/Sounds_Windows/Machines_Objects.fev'
MASTER_LIST = 'SP/Builds/Binaries/IGSoundEffectsSubsystem.U'

# Campaign levels that contain Ammo Bandito machines
LEVELS = [f'SP/Content/Maps/{name}.bsm' for name in
          ('Education', 'Ghetto', 'Redlight', 'Gallery', 'Abyss', 'Eden', 'Gulag')]

BACKUP_FOLDER = 'vending-fix-backup'
TEMP_SUFFIX = '.vendfix-tmp'

# file: (sha256 of the original, sha256 of the patched version).
# For packages this covers the uncompressed content, because different versions
# of zlib can compress the same data to different bytes.
CHECKSUMS = {
    PREFIX_MAP:
        ('5be8fac414bbc681d3721b52ed0aa2d65227542d261cc02440911841fd6cb944',
         'd3f8081d9d292126109068806ce3b2370166561e969545c550bebac79af54bbf'),
    SOUND_EVENTS:
        ('c769a6eb77221cd63ff8c88f93bb3361482e6968a6220adb5814bff0e600b731',
         'f66789b58c328181577494872a7cccac5cf329252da5fc0c6c6d63a3266b4bc1'),
    MASTER_LIST:
        ('5ebf462447b5c05463ce2b79ff718b809c6fadb6dd5d145cdd4bf84594d10c2f',
         'd00199304057e4a3d234779d6073feb9e03ce940d59a4679596b0001dd83fe88'),
    'SP/Content/Maps/Education.bsm':
        ('5e57319d855e5e2570bc35f6785ef4152d8f9aac7e6752e7f2de26ab8f5124d3',
         '1b6b61ee7e7c18e1ae24f0a5911c46df72074dbb9d6bc3753707cd22091a53c5'),
    'SP/Content/Maps/Ghetto.bsm':
        ('11ebac293948fb62886b744f9a25533c033da2fe3a23039fac87765ea6717e0c',
         '77ab777699e5115aa1cc16c646ba219a60d1fd0982233cb4339f531b655242c3'),
    'SP/Content/Maps/Redlight.bsm':
        ('6547d9f806da9749fb8771859ed6e5fa0c2dcbcba5144230cedfc7deb5252d50',
         'd144a5ef69a355b1fbcd26e6ccc3e7704ba2ceb1d9296d782431ebe7b1272ebb'),
    'SP/Content/Maps/Gallery.bsm':
        ('5918cc5d74a2aaa038802a5440174db91454fe7d696af8d691ea0434ad504e99',
         '416f066aa38d3d0bec77a2abe5776946d6e1bd80ea41f9e014d00aeffdce0629'),
    'SP/Content/Maps/Abyss.bsm':
        ('99dd93347effb0b8730c7cd3724bcc287d26150296c83a13d5224955297cd803',
         'b2a109d18cb4d942dc09a048a4b1bb4a7e48c72dec712ee08762850098f74650'),
    'SP/Content/Maps/Eden.bsm':
        ('88e6ca8b3b4a445d44b470ff046fdfc4f7c47163583a84f4009e317a6ca33e89',
         '711c7bc636eb13bc08dd0378d09ed13561775be92e0a94913f49cd74ca2c2fc3'),
    'SP/Content/Maps/Gulag.bsm':
        ('154de836ad3e81ed1dd4bed505aadeaba64c4b7e618d6147bf0a5c5d229fa77e',
         '6dfbecbe55f6a70c1e1a65aaa64083be7bd214b5a18cc53e4a371ded5a83b8e6'),
}


# ============================================================================
# 2. Binary helpers
# ============================================================================

UINT32 = struct.Struct('<I')


def read_uint32(data, pos):
    return UINT32.unpack_from(data, pos)[0]


def write_uint32(data, pos, value):
    UINT32.pack_into(data, pos, value)


def length_prefixed(text):
    """A string as stored in sound files: length, characters, terminating zero."""
    return UINT32.pack(len(text) + 1) + text + b'\0'


def read_compact(data, pos):
    """Read an Unreal "compact index", a variable-length integer.

    First byte: sign bit, continue bit, 6 bits of value.
    Later bytes: continue bit, 7 bits of value.
    Returns (value, position after it).
    """
    byte = data[pos]
    pos += 1
    negative = byte & 0x80
    more = byte & 0x40
    value = byte & 0x3F
    shift = 6
    while more:
        byte = data[pos]
        pos += 1
        more = byte & 0x80
        value |= (byte & 0x7F) << shift
        shift += 7
    return (-value if negative else value), pos


def write_compact(value):
    """Encode a non-negative integer as a compact index."""
    low_bits, value = value & 0x3F, value >> 6
    encoded = [low_bits | (0x40 if value else 0)]
    while value:
        low_bits, value = value & 0x7F, value >> 7
        encoded.append(low_bits | (0x80 if value else 0))
    return bytes(encoded)


# ============================================================================
# 3. Package: the container used by .U and .bsm files
# ============================================================================

class Property(NamedTuple):
    name: str
    encoded: bytes      # the whole property, including its name and size
    value: bytes        # just the value


class Export(NamedTuple):
    """An object stored in a package."""
    start: int          # position of the object in Package.body
    size: int
    size_field: slice   # where the export table stores that size


class Package:
    """An Unreal package, stored as a plain header followed by zlib chunks.

    On disk:  header (64 bytes), chunk count, chunk offsets, chunks
    A chunk:  compressed size, uncompressed size, zlib data

    Offsets inside a package count from the start of the header, so anything at
    offset N is found at body[N - HEADER_SIZE].
    """
    HEADER_SIZE = 64
    CHUNK_SIZE = 32768

    # Positions of fields in the header
    NAME_COUNT, NAME_TABLE = 12, 16
    EXPORT_COUNT, EXPORT_TABLE = 20, 24
    IMPORT_TABLE = 32

    # Property types that need special handling
    TYPE_BOOL, TYPE_STRUCT = 3, 10

    def __init__(self, raw):
        require(len(raw) > self.HEADER_SIZE + 4, 'file is too short')
        self.header = bytearray(raw[:self.HEADER_SIZE])
        count = read_uint32(raw, self.HEADER_SIZE)
        require(0 < count < 100000 and len(raw) > self.HEADER_SIZE + 4 + 4 * count,
                'not a compressed package')

        self._original_chunks = []      # (uncompressed, compressed)
        for offset in struct.unpack_from(f'<{count}I', raw, self.HEADER_SIZE + 4):
            packed_size, size = struct.unpack_from('<II', raw, offset)
            packed = raw[offset + 8:offset + 8 + packed_size]
            chunk = zlib.decompress(packed)
            require(len(chunk) == size, 'damaged package')
            self._original_chunks.append((chunk, packed))
        require(all(len(chunk) == self.CHUNK_SIZE for chunk, _ in self._original_chunks[:-1]),
                'unexpected chunk size')
        self.body = bytearray(b''.join(chunk for chunk, _ in self._original_chunks))

    def content(self):
        return bytes(self.header) + bytes(self.body)

    def to_bytes(self):
        """Rebuild the file. Chunks that didn't change keep their original bytes."""
        packed_chunks = []
        for index, start in enumerate(range(0, len(self.body), self.CHUNK_SIZE)):
            chunk = bytes(self.body[start:start + self.CHUNK_SIZE])
            original, packed = (self._original_chunks[index]
                                if index < len(self._original_chunks) else (None, None))
            if chunk != original:
                packed = zlib.compress(chunk, 6)
            packed_chunks.append(struct.pack('<II', len(packed), len(chunk)) + packed)

        count = len(packed_chunks)
        offsets = []
        position = self.HEADER_SIZE + 4 + 4 * count
        for chunk in packed_chunks:
            offsets.append(position)
            position += len(chunk)
        index_table = struct.pack(f'<{count + 1}I', count, *offsets)
        return bytes(self.header) + index_table + b''.join(packed_chunks)

    def table_start(self, header_field):
        """Position in the body of the table a header field points to."""
        return read_uint32(self.header, header_field) - self.HEADER_SIZE

    def read_names(self):
        """The name table. Everything else refers to names by their index in it."""
        names = []
        pos = self.table_start(self.NAME_TABLE)
        for _ in range(read_uint32(self.header, self.NAME_COUNT)):
            length, pos = read_compact(self.body, pos)
            end = pos + 2 * length                      # UTF-16, with a terminating zero
            names.append(self.body[pos:end - 2].decode('utf-16le', 'replace'))
            pos = end + 8                               # skip flags
        return names

    def find_exports(self, wanted, names):
        """Find objects by name. Returns {name: Export}."""
        found = {}
        pos = self.table_start(self.EXPORT_TABLE)
        for _ in range(read_uint32(self.header, self.EXPORT_COUNT)):
            _, pos = read_compact(self.body, pos)       # parent
            _, pos = read_compact(self.body, pos)       # class
            pos += 8                                    # container, unknown
            name_index, pos = read_compact(self.body, pos)
            name_number = read_uint32(self.body, pos)
            pos += 4 + 8                                # name number, flags
            size_start = pos
            size, pos = read_compact(self.body, pos)
            size_field = slice(size_start, pos)
            offset = 0
            if size > 0:
                offset, pos = read_compact(self.body, pos)
            pos += 4                                    # unknown

            name = names[name_index]
            if name in wanted and name_number == 0 and size > 0:
                require(name not in found, f'duplicate object {name}')
                found[name] = Export(offset - self.HEADER_SIZE, size, size_field)
        missing = set(wanted) - set(found)
        require(not missing, 'objects not found: ' + ', '.join(sorted(missing)))
        return found

    def read_properties(self, export, names):
        """Read an object's properties. They follow 8 bytes of other data."""
        body = self.body
        properties = []
        pos = export.start + 8
        while True:
            start = pos
            name_index, pos = read_compact(body, pos)
            pos += 4                                    # name number
            name = names[name_index]
            if name == 'None':                          # marks the end of the list
                require(pos == export.start + export.size, 'unexpected object layout')
                return properties

            info = body[pos]
            pos += 1
            kind = info & 0x0F
            size_code = (info >> 4) & 7
            if kind == self.TYPE_STRUCT:                # followed by the struct's name
                _, pos = read_compact(body, pos)
                pos += 4
            if size_code < 5:
                size = (1, 2, 4, 12, 16)[size_code]
            else:                                       # size stored in 1, 2 or 4 bytes
                width = {5: 1, 6: 2, 7: 4}[size_code]
                size = int.from_bytes(body[pos:pos + width], 'little')
                pos += width
            if kind == self.TYPE_BOOL:                  # the value is a bit in `info`
                size = 0
            properties.append(Property(name, bytes(body[start:pos + size]),
                                       bytes(body[pos:pos + size])))
            pos += size


# ============================================================================
# 4. Patches: each takes a file's original bytes and returns the patched bytes
# ============================================================================

# ---- Prefix map: add the missing voice groups ------------------------------
#
# Campaign levels ask for a group of lines such as "vo_vend_idle", but the map
# only lists "vo_vend_idle_01", "vo_vend_idle_02"... as separate entries.

VOICE_GROUPS = ['vo_vend_idle', 'vo_vend_use', 'vo_vend_use_nomoney',
                'vo_band_idle', 'vo_band_use', 'vo_band_use_nomoney', 'vo_band_exit']


class VoiceEntry(NamedTuple):
    name: str
    bank: tuple         # (bank type, bank number): which sound bank to play from
    duration: int       # length of the first sample, in milliseconds
    variants: list      # (variant number, sample index in the bank)

    def to_bytes(self):
        return b''.join([
            UINT32.pack(len(self.name)), self.name.encode('latin1'),
            struct.pack('<4I', *self.bank, self.duration, len(self.variants)),
            *(struct.pack('<II', *variant) for variant in self.variants)])


def read_voice_entries(data):
    entries = []
    pos = 0
    while pos < len(data):
        name_end = pos + 4 + read_uint32(data, pos)
        name = data[pos + 4:name_end].decode('latin1')
        bank_type, bank_number, duration, count = struct.unpack_from('<4I', data, name_end)
        pos = name_end + 16
        variants = [struct.unpack_from('<II', data, pos + 8 * i) for i in range(count)]
        pos += 8 * count
        entries.append(VoiceEntry(name, (bank_type, bank_number), duration, variants))
    return entries


def make_voice_group(name, entries):
    """Combine the numbered entries for a line into one entry with several variants."""
    lines = [e for e in entries if re.fullmatch(re.escape(name) + r'_\d\d', e.name)]
    require(lines, f'no voice lines found for {name}')
    require(len({line.bank for line in lines}) == 1, f'{name} lines are in different banks')
    variants = []
    for line in lines:
        number = int(line.name[-2:])
        _, sample_index = line.variants[0]
        variants.append((number, sample_index))
    return VoiceEntry(name, lines[0].bank, lines[0].duration, variants)


def patch_prefix_map(raw, _path):
    entries = read_voice_entries(raw)
    existing = {entry.name for entry in entries}
    require(not existing.intersection(VOICE_GROUPS), 'voice groups already present')
    entries += [make_voice_group(name, entries) for name in VOICE_GROUPS]
    entries.sort(key=lambda entry: entry.name)          # the game's file is sorted
    return b''.join(entry.to_bytes() for entry in entries)


# ---- Sound events: menu greeting and overlapping hums ----------------------
#
# Opening a machine pauses the game. Only events with two particular flags can
# play then, and the Bandito's greeting lacks them.
# The hum could also only play on one machine at a time, so machines near each
# other cut each other off.

PAUSE_FLAGS = {b'MinorPauseException', b'AllowPlayDuringMinorPause'}
HUM_EVENTS = [b'machine_vending_idle', b'machine_vending_idle_sweetner']
MAX_HUMS = 4


class EventFile:
    VERSION = 0x3B0000
    MEMORY_SIZES = (8, 12)      # header fields that appear to reserve memory

    # Positions of fields, counted from the end of an event's name
    SOUND_CONE = 92             # inner angle, outer angle, outer volume
    MAX_PLAYBACKS = 104
    FLAGS = 224

    def __init__(self, raw):
        require(raw[:4] == b'FEV1' and read_uint32(raw, 4) == self.VERSION,
                'unexpected sound event file version')
        self.data = bytearray(raw)

    def find(self, name):
        """Position just after an event's name."""
        stored_name = length_prefixed(name)
        require(self.data.count(stored_name) == 1, f'event not found: {name.decode()}')
        return self.data.index(stored_name) + len(stored_name)

    def read_flags(self, name):
        """Returns (where the event's flag list is, names of the flags)."""
        start = self.find(name) + self.FLAGS
        flags = set()
        pos = start + 4
        for _ in range(read_uint32(self.data, start)):
            length = read_uint32(self.data, pos)
            flags.add(bytes(self.data[pos + 4:pos + 4 + length - 1]))
            pos += 4 + length
            require(struct.unpack_from('<II', self.data, pos) == (0, 1),   # integer, value 1
                    'unexpected event flag')
            pos += 8
        # The category list comes next: a count, a name length, then the name
        require(self.data[pos + 8:pos + 14] == b'SFX_A/', 'unexpected event layout')
        return slice(start, pos), flags

    def copy_flags(self, source, target):
        source_list, flags = self.read_flags(source)
        require(flags == PAUSE_FLAGS, f'unexpected flags on {source.decode()}')
        target_list, flags = self.read_flags(target)
        require(not flags, f'{target.decode()} already has flags')
        self.data[target_list] = self.data[source_list]

    def set_max_playbacks(self, name, limit):
        event = self.find(name)
        # Check the neighbouring field, to be sure this is the right place
        cone = struct.unpack_from('<3f', self.data, event + self.SOUND_CONE)
        require(cone == (360, 360, 1)
                and read_uint32(self.data, event + self.MAX_PLAYBACKS) == 1,
                f'unexpected settings on {name.decode()}')
        write_uint32(self.data, event + self.MAX_PLAYBACKS, limit)

    def reserve_memory(self, extra):
        for field in self.MEMORY_SIZES:
            write_uint32(self.data, field, read_uint32(self.data, field) + extra)


def patch_sound_events(raw, _path):
    events = EventFile(raw)
    events.copy_flags(source=b'vo_machines_bandito_noMoney',
                      target=b'vo_machines_bandito_enter')
    for name in HUM_EVENTS:
        events.set_max_playbacks(name, MAX_HUMS)
    events.reserve_memory(17 * 1024)            # more than the additions should need
    return bytes(events.data)


# ---- Master list: load the Bandito's responses -----------------------------
#
# The game only loads sound responses named in this package. It has the DLC's
# names for the Bandito's responses, not the ones used by campaign levels. These
# four entries are disabled in every level, so their slots can be reused.

HUM_RESPONSES = ['Vending_AmmoAlive_VendingWide',
                 'Vending_AmmoAlive_VendingWide_sweetener']
REUSED_SLOTS = {
    'AccordianGateCollided': 'Vending_AmmoInteracting_VendingWide',     # greeting
    'AccordianGateWeaponImpacted': 'Vending_AmmoWaiting_VendingWide',   # goodbye
    'BalloonsWeaponImpacted': HUM_RESPONSES[0],
    'CrateBox_ContainerCollided': HUM_RESPONSES[1],
}


def name_table_entry(name):
    return write_compact(len(name) + 1) + (name + '\0').encode('utf-16le')


def patch_master_list(raw, _path):
    package = Package(raw)
    names_start = package.table_start(Package.NAME_TABLE)
    names_end = package.table_start(Package.IMPORT_TABLE)
    require(0 <= names_start < names_end < package.table_start(Package.EXPORT_TABLE),
            'unexpected package layout')

    table = bytes(package.body[names_start:names_end])
    for old, new in REUSED_SLOTS.items():
        old_entry, new_entry = name_table_entry(old), name_table_entry(new)
        require(table.count(old_entry) == 1 and new_entry not in table,
                'unexpected master list')
        table = table.replace(old_entry, new_entry)

    # The tables after the names have moved, so update the header to match
    growth = len(table) - (names_end - names_start)
    package.body[names_start:names_end] = table
    for field in (Package.IMPORT_TABLE, Package.EXPORT_TABLE):
        write_uint32(package.header, field, read_uint32(package.header, field) + growth)
    return package.to_bytes()


# ---- Levels: switch the Bandito's hum back on ------------------------------
#
# The hum's responses were disabled when the levels were built, because they
# name a machine class that doesn't exist. Point them at the real class, copying
# the details from a response in the same level that works.

WORKING_RESPONSE = 'Vending_Ammo_CommonWeaponImpacted'
DISABLED_RESPONSE_LAYOUT = [
    'FilteredState', 'Event', 'SourceClassName', 'StaticMesh', 'Chance', 'Specification',
    'LevelContext', 'bLevelContextsMoved', 'bFilteredBySeekfreeBake']


def keep_only_level(prop, level_name, names):
    """Shorten a LevelContext property, a list of level names, to just one level.

    This makes room for the class reference. The other names aren't needed, as
    each level file has its own copy of the response.
    """
    count, pos = read_compact(prop.value, 0)
    matching = []
    for _ in range(count):
        start = pos
        name_index, pos = read_compact(prop.value, pos)
        pos += 4                                        # name number
        if names[name_index] == level_name:
            matching.append(prop.value[start:pos])
    require(len(matching) == 1, f'{level_name} not found in sound response')

    value = write_compact(1) + matching[0]
    # Before the value come an info byte and a one-byte size (size code 5)
    before_size = prop.encoded[:-len(prop.value) - 1]
    require((before_size[-1] >> 4) & 7 == 5, 'unexpected sound response')
    return before_size + bytes([len(value)]) + value


def enable_response(package, response, working, level_name, names):
    properties = package.read_properties(response, names)
    require([prop.name for prop in properties] == DISABLED_RESPONSE_LAYOUT,
            'unexpected sound response')

    parts = [bytes(package.body[response.start:response.start + 8])]
    for prop in properties:
        if prop.name == 'FilteredState':
            parts.append(working['FilteredState'])
        elif prop.name == 'SourceClassName':
            parts += [working['SourceClassName'], working['SourceClass']]
        elif prop.name == 'LevelContext':
            parts.append(keep_only_level(prop, level_name, names))
        elif prop.name != 'bFilteredBySeekfreeBake':    # this one marks it as disabled
            parts.append(prop.encoded)
    parts.append(write_compact(names.index('None')) + bytes(4))     # end of the list
    new = b''.join(parts)

    # Overwrite in place, so nothing else in the level has to move
    new_size = write_compact(len(new))
    field = response.size_field
    require(len(new) <= response.size and len(new_size) == field.stop - field.start,
            'patched sound response does not fit')
    package.body[response.start:response.start + len(new)] = new
    package.body[field] = new_size


def patch_level(raw, path):
    level_name = 'Level_' + Path(path).stem
    package = Package(raw)
    names = package.read_names()
    exports = package.find_exports([WORKING_RESPONSE, *HUM_RESPONSES], names)
    working = {prop.name: prop.encoded
               for prop in package.read_properties(exports[WORKING_RESPONSE], names)}
    require('SourceClass' in working, 'level has no Ammo Bandito')
    for name in HUM_RESPONSES:
        enable_response(package, exports[name], working, level_name, names)
    return package.to_bytes()


PATCHES = {
    PREFIX_MAP: patch_prefix_map,
    SOUND_EVENTS: patch_sound_events,
    MASTER_LIST: patch_master_list,
    **{level: patch_level for level in LEVELS},
}


# ============================================================================
# 5. Installing
# ============================================================================

ORIGINAL, PATCHED, UNKNOWN, MISSING = 'original', 'patched', 'unknown', 'missing'

# What reading a damaged or unexpected file can raise
FORMAT_ERRORS = (FixError, struct.error, zlib.error, IndexError)


def checksum(raw, path):
    is_package = path == MASTER_LIST or path in LEVELS
    return hashlib.sha256(Package(raw).content() if is_package else raw).hexdigest()


def file_state(folder, path):
    """Whether folder/path is the original, the patched version, or neither."""
    file = folder / path
    if not file.is_file():
        return MISSING
    try:
        found = checksum(file.read_bytes(), path)
    except FORMAT_ERRORS:
        return UNKNOWN
    original, patched = CHECKSUMS[path]
    return {original: ORIGINAL, patched: PATCHED}.get(found, UNKNOWN)


def write_file(file, data):
    """Write a temporary file, then swap it in, so a crash can't leave half a file."""
    file.parent.mkdir(parents=True, exist_ok=True)
    temp = file.with_name(file.name + TEMP_SUFFIX)
    try:
        with open(temp, 'wb') as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        if file.exists():
            shutil.copymode(file, temp)
        os.replace(temp, file)
    finally:
        if temp.exists():
            temp.unlink()


def steam_folders():
    """Places Steam is usually installed."""
    if os.name != 'nt':
        home = Path.home()
        return [home / '.local/share/Steam',
                home / '.steam/steam',
                home / '.var/app/com.valvesoftware.Steam/.local/share/Steam']

    import winreg
    folders = []
    for hive, key, value in (
            (winreg.HKEY_CURRENT_USER, r'Software\Valve\Steam', 'SteamPath'),
            (winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\WOW6432Node\Valve\Steam', 'InstallPath')):
        try:
            with winreg.OpenKey(hive, key) as opened:
                folders.append(Path(winreg.QueryValueEx(opened, value)[0]))
        except OSError:
            pass
    return folders + [Path(r'C:\Program Files (x86)\Steam')]


def steam_libraries(steam):
    """The Steam folder itself, plus any library folders on other drives."""
    libraries = [steam]
    config = steam / 'steamapps/libraryfolders.vdf'
    if config.is_file():
        text = config.read_text('utf-8', 'replace')
        libraries += [Path(path.replace('\\\\', '\\'))
                      for path in re.findall(r'"path"\s+"([^"]+)"', text)]
    return libraries


def is_game_folder(folder):
    return (folder / MASTER_LIST).is_file()


def find_game(chosen):
    if chosen:
        folder = Path(chosen).expanduser().resolve()
        for candidate in (folder, *folder.parents):     # accept a subfolder of the game too
            if is_game_folder(candidate):
                return candidate
        raise FixError(f'BioShock 2 was not found in {folder}')

    found = {(library / 'steamapps/common/BioShock 2').resolve()
             for steam in steam_folders() for library in steam_libraries(steam)}
    found = sorted(filter(is_game_folder, found))
    require(found, 'BioShock 2 was not found. Use --game "path to the BioShock 2 folder".\n'
                   '(BioShock 2 Remastered is a different game and does not need this.)')
    require(len(found) == 1, 'Found more than one copy; pick one with --game:\n  '
                             + '\n  '.join(map(str, found)))
    return found[0]


def game_is_running():
    exe = b'bioshock2.exe'
    if os.name == 'nt':
        try:
            return exe in subprocess.run(['tasklist'], capture_output=True).stdout.lower()
        except OSError:
            return False
    for process in Path('/proc').glob('[0-9]*/cmdline'):
        try:
            program = process.read_bytes().split(b'\0')[0]   # ignore its arguments
            if program.lower().endswith(exe):
                return True
        except OSError:                                 # it ended, or isn't ours
            pass
    return False


def confirm(question):
    try:
        return input(question + ' [y/N] ').strip().lower() in ('y', 'yes')
    except EOFError:
        return False


def file_list(paths):
    return ''.join(f'\n  {path}' for path in paths)


def back_up(game, path, raw):
    backup = game / BACKUP_FOLDER
    if file_state(backup, path) != ORIGINAL:
        write_file(backup / path, raw)
        require(file_state(backup, path) == ORIGINAL, f'{path}: the backup failed its check')


def restore(game, path):
    write_file(game / path, (game / BACKUP_FOLDER / path).read_bytes())


def patch_file(game, path):
    raw = (game / path).read_bytes()
    patched = PATCHES[path](raw, path)
    require(checksum(patched, path) == CHECKSUMS[path][1],
            f'{path}: the patched file failed its check')
    back_up(game, path, raw)
    write_file(game / path, patched)


def roll_back(game, paths):
    """Undo a failed install as far as possible, and say how it went."""
    stuck = []
    for path in paths:
        try:
            if file_state(game, path) != ORIGINAL:
                restore(game, path)
        except OSError:
            stuck.append(path)
    if stuck:
        outcome = ('These files could not be put back, so verify the game files in Steam:'
                   + file_list(stuck))
    else:
        outcome = 'The original files were put back.'
    print('\nSomething went wrong. ' + outcome, file=sys.stderr)


def install(game, paths, ask):
    states = {path: file_state(game, path) for path in paths}
    unusable = [path for path in paths if states[path] in (UNKNOWN, MISSING)]
    require(not unusable,
            'These files are missing or are not the version this fix was made for:'
            + file_list(unusable)
            + '\nNothing was changed. Verify the game files in Steam, then try again.')

    to_patch = [path for path in paths if states[path] == ORIGINAL]
    if not to_patch:
        print('Everything is already installed.')
        return

    backup_size = sum((game / path).stat().st_size for path in to_patch)
    print(f'{len(to_patch)} file(s) to patch. Originals are kept in "{BACKUP_FOLDER}" '
          f'in the game folder (about {backup_size / 1e6:.0f} MB).')
    require(shutil.disk_usage(game).free > backup_size * 1.2 + 200e6,
            'Not enough free disk space.')
    if ask and not confirm('Install?'):
        print('Cancelled.')
        return

    started = []
    try:
        for path in to_patch:
            started.append(path)
            patch_file(game, path)
            print('  patched', path)
    except BaseException:                               # including Ctrl+C
        roll_back(game, started)
        raise
    print('Done. Start the game and go and annoy a vending machine.')


def uninstall(game, paths, ask):
    states = {path: file_state(game, path) for path in paths}
    for path in paths:
        if states[path] in (UNKNOWN, MISSING):
            print(f'  skipping {path} ({states[path]})')

    to_restore = [path for path in paths if states[path] == PATCHED]
    if not to_restore:
        print('Nothing to uninstall.')
        return

    no_backup = [path for path in to_restore
                 if file_state(game / BACKUP_FOLDER, path) != ORIGINAL]
    require(not no_backup,
            'No usable backup for:' + file_list(no_backup)
            + '\nNothing was changed. Verify the game files in Steam to get the originals back.')
    if ask and not confirm(f'Restore {len(to_restore)} original file(s)?'):
        print('Cancelled.')
        return

    for path in to_restore:
        restore(game, path)
        print('  restored', path)
    print(f'Done. You can delete the "{BACKUP_FOLDER}" folder in the game folder if you like.')


def show_status(game, paths):
    for path in paths:
        print(f'  {file_state(game, path):9} {path}')


# ============================================================================
# 6. Command line
# ============================================================================

def parse_arguments():
    usage = __doc__.split('\nHow this file')[0]
    parser = argparse.ArgumentParser(
        description=usage, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('command', nargs='?', default='install',
                        choices=['install', 'uninstall', 'status'])
    parser.add_argument('--game', metavar='PATH', help='the BioShock 2 folder')
    parser.add_argument('--no-hum', action='store_true', help='leave the level files alone')
    parser.add_argument('--yes', '-y', action='store_true', help="don't ask for confirmation")
    return parser.parse_args()


def run(args):
    game = find_game(args.game)
    print('Game folder:', game)
    all_files = list(PATCHES)
    if args.command == 'status':
        show_status(game, all_files)
        return

    require(not game_is_running(), 'BioShock 2 is running. Close it first.')
    if args.command == 'uninstall':
        uninstall(game, all_files, ask=not args.yes)
    else:
        files = [path for path in all_files if not (args.no_hum and path in LEVELS)]
        install(game, files, ask=not args.yes)


def main():
    args = parse_arguments()
    try:
        run(args)
    except (*FORMAT_ERRORS, OSError) as error:
        print(f'\nError: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
