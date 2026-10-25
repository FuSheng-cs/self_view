"""Low-rate native counters; no packet contents, destinations or window titles."""
from __future__ import annotations

import ctypes as C
from ctypes import wintypes as W
import os
import time
import uuid

U64 = C.c_ulonglong


class IfRow(C.Structure):
    _fields_ = [('luid', U64), ('index', W.DWORD), ('guid', C.c_byte*16),
                ('alias', W.WCHAR*257), ('description', W.WCHAR*257), ('physical_len', W.DWORD),
                ('physical', C.c_byte*32), ('permanent', C.c_byte*32)] + [
                (name, W.DWORD) for name in ('mtu','type','tunnel','media','physical_media','access','direction')] + [
                ('flags', C.c_ubyte), ('oper', W.DWORD), ('admin', W.DWORD), ('connected', W.DWORD),
                ('network_guid', C.c_byte*16), ('connection_type', W.DWORD)] + [
                (name, U64) for name in ('tx_speed','rx_speed','rx','in_ucast','in_nucast','in_discards','in_errors',
                    'in_unknown','in_ucast_bytes','in_multicast_bytes','in_broadcast_bytes','tx',
                    'out_ucast','out_nucast','out_discards','out_errors','out_ucast_bytes',
                    'out_multicast_bytes','out_broadcast_bytes','out_queue')]


class IfTable(C.Structure):
    _fields_ = [('count', W.DWORD), ('rows', IfRow*1)]


class ProcessEntry(C.Structure):
    _fields_ = [('size', W.DWORD), ('usage', W.DWORD), ('pid', W.DWORD), ('heap', C.c_size_t),
                ('module', W.DWORD), ('threads', W.DWORD), ('parent', W.DWORD),
                ('priority', W.LONG), ('flags', W.DWORD), ('exe', W.WCHAR*260)]


class Reader:
    def __init__(self):
        self.kernel = C.windll.kernel32
        self.ip = C.windll.iphlpapi
        self.wts = C.windll.wtsapi32
        self.kernel.OpenProcess.restype = W.HANDLE
        self.kernel.OpenProcess.argtypes = [W.DWORD, W.BOOL, W.DWORD]
        self.kernel.CloseHandle.argtypes = [W.HANDLE]
        self.kernel.CreateToolhelp32Snapshot.restype = W.HANDLE
        self.kernel.Process32FirstW.argtypes = self.kernel.Process32NextW.argtypes = [W.HANDLE, C.POINTER(ProcessEntry)]
        self.kernel.GetProcessTimes.argtypes = [W.HANDLE]+[C.POINTER(W.FILETIME)]*4
        self.ip.GetIfTable2.argtypes = [C.POINTER(C.c_void_p)]
        self.ip.FreeMibTable.argtypes = [C.c_void_p]
        self.wts.WTSQuerySessionInformationW.argtypes = [W.HANDLE,W.DWORD,C.c_int,C.POINTER(C.c_void_p),C.POINTER(W.DWORD)]
        self.wts.WTSFreeMemory.argtypes = [C.c_void_p]

    def network(self):
        pointer = C.c_void_p()
        if self.ip.GetIfTable2(C.byref(pointer)) != 0: return {}
        try:
            count = C.cast(pointer, C.POINTER(W.DWORD)).contents.value
            if count > 4096: return {}
            rows = C.cast(pointer.value+IfTable.rows.offset, C.POINTER(IfRow))
            # Physical Ethernet/Wi-Fi only: do not count the same VPN packet twice.
            return {int(r.luid): (int(r.rx), int(r.tx)) for r in (rows[i] for i in range(count))
                    if r.flags & 1 and r.type in (6,71) and r.oper == 1 and r.tunnel == 0}
        finally:
            self.ip.FreeMibTable(pointer)

    def cpu(self):
        values = [W.FILETIME() for _ in range(3)]
        if not self.kernel.GetSystemTimes(*(C.byref(v) for v in values)): return None
        return tuple((v.dwHighDateTime << 32)+v.dwLowDateTime for v in values)

    def processes(self):
        result = {}
        handle = self.kernel.CreateToolhelp32Snapshot(2, 0)
        if handle == C.c_void_p(-1).value: return result
        try:
            item = ProcessEntry(); item.size = C.sizeof(item)
            more = self.kernel.Process32FirstW(handle, C.byref(item))
            while more:
                process = self.kernel.OpenProcess(0x1000, False, item.pid)
                if process:
                    try:
                        values = [W.FILETIME() for _ in range(4)]
                        if self.kernel.GetProcessTimes(process, *(C.byref(v) for v in values)):
                            ticks = [(v.dwHighDateTime << 32)+v.dwLowDateTime for v in values]
                            result[item.pid] = (item.exe.lower()[:200], ticks[0], ticks[2]+ticks[3])
                    finally: self.kernel.CloseHandle(process)
                more = self.kernel.Process32NextW(handle, C.byref(item))
        finally: self.kernel.CloseHandle(handle)
        return result

    def screen(self):
        pointer, size = C.c_void_p(), W.DWORD()
        if not self.wts.WTSQuerySessionInformationW(None, 0xFFFFFFFF, 25, C.byref(pointer), C.byref(size)): return 'unknown'
        try:
            # WTSINFOEX: DWORD Level, aligned union at offset 8. Level1 flags at +8.
            if size.value < 20 or C.cast(pointer, C.POINTER(W.DWORD)).contents.value != 1: return 'unknown'
            flag = C.cast(pointer.value+16, C.POINTER(W.LONG)).contents.value
            return {0: 'locked', 1: 'unlocked'}.get(flag, 'unknown')
        finally: self.wts.WTSFreeMemory(pointer)


def delta_network(previous, current):
    if not current: return None, None, 'unsupported'
    if not previous: return None, None, 'warming_up'
    if current.keys() != previous.keys(): return None, None, 'counter_reset'
    diffs = [(current[key][0]-value[0], current[key][1]-value[1]) for key,value in previous.items()]
    if any(rx < 0 or tx < 0 for rx,tx in diffs): return None, None, 'counter_reset'
    return sum(r[0] for r in diffs), sum(r[1] for r in diffs), 'available'


class Metrics:
    def __init__(self, reader=None):
        self.reader = reader or Reader()
        self.last = None
        self.window = None
        self.network = {}
        self.cpu = None
        self.processes = {}
        self.status = 'warming_up'
        self.last_input_at = None

    def sample(self, now, current, idle, pid=0):
        if self.last is not None and now-self.last < 30: return []
        network, cpu, processes, screen = self.reader.network(), self.reader.cpu(), self.reader.processes(), self.reader.screen()
        rows = []
        gap = self.last is None or now-self.last > 120 or now <= self.last
        rx, tx, status = delta_network(self.network, network) if not gap else (None,None,'warming_up')
        self.status = status
        cpu_percent = None
        if not gap and cpu and self.cpu:
            diff = [a-b for a,b in zip(cpu,self.cpu)]
            total = diff[1]+diff[2]
            if total > 0 and all(n >= 0 for n in diff): cpu_percent = max(0,min(100,100*(total-diff[0])/total))
        process_cpu = []
        if not gap:
            for key,(name,created,ticks) in processes.items():
                old = self.processes.get(key)
                if old and old[1] == created and ticks >= old[2]:
                    percent = min(100,100*(ticks-old[2])/((now-self.last)*10_000_000*(os.cpu_count() or 1)))
                    if percent >= .1: process_cpu.append((key,name,round(percent,2)))
        input_at = now-idle
        input_changed = self.last_input_at is not None and input_at-self.last_input_at > 1
        app, label = current if current else ('','')
        app,label=app[:200],label[:100]
        key = (app, screen, idle < 180)
        if self.window and (gap or key != self.window.pop('_key', key)):
            rows.append(self._finish())
        if self.window: self.window['_key'] = key
        if not gap:
            if self.window is None:
                self.window = {'id':'win-evidence:'+str(uuid.uuid4()), 'kind':'device_activity',
                    'start':self.last, 'end':now, 'sampled_at':now, 'app':app,'label':label,
                    'source':'windows_native','rx_bytes':0,'tx_bytes':0,'network_scope':'device','network_type':'physical',
                    'resolution_seconds':30, '_key':key,
                    'data':{'screen_state':screen,'sample_count':0,'interactive_samples':0,'input_changes':0,
                            'network_state':'available','interface_count':len(network),'background_processes':[]}}
            w, data = self.window, self.window['data']
            w['end'] = w['sampled_at'] = now
            w['resolution_seconds'] = now-w['start']
            if rx is None or w['rx_bytes'] is None:
                w['rx_bytes'] = w['tx_bytes'] = None
                data['network_state'] = status if status != 'available' else 'partial'
            else:
                w['rx_bytes'] += rx; w['tx_bytes'] += tx
            data['sample_count'] += 1
            data['interactive_samples'] += int(idle < 180 and screen != 'locked')
            data['input_changes'] += int(input_changed)
            data['idle_seconds_end'] = idle
            if cpu_percent is not None: data['cpu_percent'] = round(cpu_percent,2)
            data['foreground_cpu_percent'] = next((v for key_,_,v in process_cpu if key_ == pid),None)
            data['background_processes'] = [{'app':name,'cpu_percent':v} for key_,name,v in sorted(process_cpu,key=lambda p:-p[2]) if key_ != pid][:3]
            # Quiet, unchanged applications need at most one record per five minutes.
            if now-w['start'] >= (60 if idle < 180 else 300): rows.append(self._finish())
        self.last, self.network, self.cpu, self.processes, self.last_input_at = now, network, cpu, processes, input_at
        return [r for r in rows if r]

    def _finish(self):
        row, self.window = self.window, None
        if row: row.pop('_key',None)
        return row

    def flush(self):
        return self._finish()
