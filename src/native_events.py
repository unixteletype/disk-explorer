"""Metadata-only native change signals for a bounded watch session.

Signals are hints, never authority for deletion or freshness. Paths are not
logged or retained. This module does not start a daemon or promise offline replay.
"""
from contextlib import contextmanager
import ctypes as c
import os
import select
import struct
import sys
import time


# inotify(7): unmount, overflow, ignored, delete-self, move-self.
LINUX_GAP = 0x2000 | 0x4000 | 0x8000 | 0x400 | 0x800
LINUX_EVENTS = 0x2 | 0x4 | 0x8 | 0x40 | 0x80 | 0x100 | 0x200 | 0x400 | 0x800
# FSEvents.h: must-scan-subdirs, drops, wrapped IDs, root or mount changes.
MAC_GAP = 1 | 2 | 4 | 8 | 32 | 64 | 128


def classify_linux(flags):
    return 'gap' if flags & LINUX_GAP else 'changed'


def classify_mac(flags):
    return 'gap' if flags & MAC_GAP else 'changed'


def binding(lib, name, result, *arguments):
    fn = getattr(lib, name)
    fn.restype = result
    fn.argtypes = arguments
    return fn


class LinuxWatch:
    def __init__(self, path):
        libc = c.CDLL(None, use_errno=True)
        init = binding(libc, 'inotify_init1', c.c_int, c.c_int)
        add = binding(libc, 'inotify_add_watch', c.c_int, c.c_int, c.c_char_p, c.c_uint32)
        self.fd = init(os.O_NONBLOCK | os.O_CLOEXEC)
        if self.fd < 0:
            raise OSError(c.get_errno(), 'inotify initialization failed')
        try:
            # IN_ONLYDIR and IN_DONT_FOLLOW constrain the registered path.
            if add(self.fd, os.fsencode(path), LINUX_EVENTS | 0x01000000 | 0x02000000) < 0:
                raise OSError(c.get_errno(), 'inotify watch unavailable')
        except BaseException:
            self.close()
            raise

    def wait(self, seconds):
        if not select.select([self.fd], [], [], seconds)[0]:
            return 'timeout'
        try:
            data = os.read(self.fd, 65536)
        except BlockingIOError:
            return 'timeout'
        if not data:
            return 'gap'
        offset = 0
        while offset < len(data):
            if len(data)-offset < 16:
                return 'gap'
            _, flags, _, size = struct.unpack_from('iIII', data, offset)
            offset += 16 + size
            if offset > len(data) or classify_linux(flags) == 'gap':
                return 'gap'
        return 'changed'

    def close(self):
        os.close(self.fd)


class MacWatch:
    def __init__(self, path):
        core = c.CDLL('/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation')
        fs = c.CDLL('/System/Library/Frameworks/CoreServices.framework/CoreServices')
        ptr = c.c_void_p
        string = binding(core, 'CFStringCreateWithFileSystemRepresentation', ptr, ptr, c.c_char_p)
        array = binding(core, 'CFArrayCreate', ptr, ptr, c.POINTER(ptr), c.c_long, ptr)
        release = binding(core, 'CFRelease', None, ptr)
        loop = binding(core, 'CFRunLoopGetCurrent', ptr)
        self.mode = ptr.in_dll(core, 'kCFRunLoopDefaultMode')
        self.run = binding(core, 'CFRunLoopRunInMode', c.c_int32, ptr, c.c_double, c.c_bool)
        callback_type = c.CFUNCTYPE(None, ptr, ptr, c.c_size_t, ptr, c.POINTER(c.c_uint32), c.POINTER(c.c_uint64))
        self.result = None

        @callback_type
        def receive(stream, context, count, paths, flags, ids):
            # Never dereference event filenames. Treat a dropped event as a gap.
            if count > 4096 or any(classify_mac(flags[i]) == 'gap' for i in range(count)):
                self.result = 'gap'
            elif count and self.result != 'gap':
                self.result = 'changed'
        self.callback = receive  # Retain until the stream is invalidated.
        create = binding(fs, 'FSEventStreamCreate', ptr, ptr, callback_type, ptr, ptr, c.c_uint64, c.c_double, c.c_uint32)
        schedule = binding(fs, 'FSEventStreamScheduleWithRunLoop', None, ptr, ptr, ptr)
        start = binding(fs, 'FSEventStreamStart', c.c_bool, ptr)
        self.stop = binding(fs, 'FSEventStreamStop', None, ptr)
        self.invalidate = binding(fs, 'FSEventStreamInvalidate', None, ptr)
        self.release = binding(fs, 'FSEventStreamRelease', None, ptr)
        self.stream = None
        self.started = False
        name = string(None, os.fsencode(path))
        if not name:
            raise OSError('FSEvents path unavailable')
        names = None
        try:
            names = array(None, (ptr*1)(name), 1, None)
            if not names:
                raise OSError('FSEvents path array unavailable')
            # SinceNow, NoDefer | WatchRoot | FileEvents.
            self.stream = create(None, receive, None, names, (1<<64)-1, .05, 0x2|0x4|0x10)
            if not self.stream:
                raise OSError('FSEvents stream unavailable')
            schedule(self.stream, loop(), self.mode)
            self.started = start(self.stream)
            if not self.started:
                raise OSError('FSEvents start failed')
        except BaseException:
            self.close()
            raise
        finally:
            if names:
                release(names)
            release(name)

    def wait(self, seconds):
        deadline = time.monotonic()+seconds
        while self.result is None and time.monotonic() < deadline:
            self.run(self.mode, max(.001, deadline-time.monotonic()), True)
        result = self.result or 'timeout'
        self.result = None
        return result

    def close(self):
        if self.stream:
            if self.started:
                self.stop(self.stream)
            self.invalidate(self.stream)
            self.release(self.stream)
            self.stream = None


@contextmanager
def watcher(path):
    if sys.platform not in ('darwin','linux'):
        raise OSError('Native watcher unavailable on this platform')
    watch = MacWatch(path) if sys.platform == 'darwin' else LinuxWatch(path)
    try:
        yield watch
    finally:
        watch.close()
