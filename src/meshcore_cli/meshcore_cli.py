#!/usr/bin/python
"""
    mccli.py : CLI interface to MeschCore BLE companion app
"""

import asyncio
import os, sys, io, platform, shutil
import string
import time, datetime
import getopt, json, shlex, re
import logging
import requests
import serial.tools.list_ports
import traceback
import subprocess
import math
from types import SimpleNamespace
from prompt_toolkit.shortcuts import PromptSession
from prompt_toolkit.shortcuts import CompleteStyle
from prompt_toolkit.completion import NestedCompleter, PathCompleter, Completer, Completion
from prompt_toolkit.history import FileHistory
from prompt_toolkit.document import Document
from prompt_toolkit.formatted_text import ANSI
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.shortcuts import radiolist_dialog
from prompt_toolkit.completion.word_completer import WordCompleter
from prompt_toolkit.patch_stdout import patch_stdout

try:
    from bleak import BleakScanner, BleakClient
    from bleak.exc import BleakError, BleakDBusError
    BLEAK_AVAILABLE = True
except ImportError:
    BLEAK_AVAILABLE = False

try:
    from zeroconf import ServiceStateChange
    from zeroconf.asyncio import AsyncZeroconf, AsyncServiceBrowser, AsyncServiceInfo
    ZEROCONF_AVAILABLE = True
except ImportError:
    ZEROCONF_AVAILABLE = False

from meshcore import MeshCore, EventType, logger

# Version
VERSION = "v1.6.19"

# default ble address is stored in a config file
MCCLI_CONFIG_DIR = os.path.expanduser("~/.config/meshcore/")
MCCLI_ADDRESS = MCCLI_CONFIG_DIR + "default_address"
MCCLI_HISTORY_FILE = MCCLI_CONFIG_DIR + "history"
MCCLI_INIT_SCRIPT = MCCLI_CONFIG_DIR + "init"
MCCLI_SCOPES_FILE = MCCLI_CONFIG_DIR + "scopes"

# Per channel scope overrides, one "<channel name> <scope>" per line.
SCOPES = {}
if os.path.exists(MCCLI_SCOPES_FILE) :
    with open(MCCLI_SCOPES_FILE, "r") as lines:
        for line in lines:
            try:
                line = line.strip()
                if line == "" or line.startswith(";"):
                    continue
                channel, scope = line.split()
                SCOPES[channel] = scope
            except ValueError as e:
                logger.error(f"while reading scope file {MCCLI_SCOPES_FILE}: {e} ... proceeding")

PAYLOAD_TYPENAMES = ["REQ", "RESPONSE", "TEXT_MSG", "ACK", "ADVERT", "GRP_TXT", "GRP_DATA", "ANON_REQ", "PATH", "TRACE", "MULTIPART", "CONTROL"]
ROUTE_TYPENAMES = ["TC_FLOOD", "FLOOD", "DIRECT", "TC_DIRECT"]
CONTACT_TYPENAMES = ["NONE","CLI","REP","ROOM","SENS"]

# mDNS service type browsed to discover companion radios reachable over tcp
MDNS_SERVICE = "_meshcore._tcp.local."

# Fallback address if config file not found
# if None or "" then a scan is performed
ADDRESS = ""
JSON = False

PS = None
CS = None
DS = None

# Ansi colors
ANSI_END = "\033[0m"
ANSI_INVERT = "\033[7m"
ANSI_NORMAL = "\033[27m"
ANSI_GREEN = "\033[0;32m"
ANSI_BGREEN = "\033[1;32m"
ANSI_DGREEN="\033[0;38;5;22m"
ANSI_BLUE = "\033[0;34m"
ANSI_BBLUE = "\033[1;34m"
ANSI_RED = "\033[0;31m"
ANSI_BRED = "\033[1;31m"
ANSI_MAGENTA = "\033[0;35m"
ANSI_BMAGENTA = "\033[1;35m"
ANSI_CYAN = "\033[0;36m"
ANSI_BCYAN = "\033[1;36m"
ANSI_LIGHT_BLUE = "\033[0;94m"
ANSI_LIGHT_GREEN = "\033[0;92m"
ANSI_LIGHT_YELLOW = "\033[0;93m"
ANSI_LIGHT_GRAY="\033[0;38;5;247m"
ANSI_BGRAY="\033[1;38;5;247m"
ANSI_GRAY_BACK="\033[48;5;247m"
ANSI_RESET_BACK="\033[49m"
ANSI_ORANGE="\033[0;38;5;214m"
ANSI_BORANGE="\033[1;38;5;214m"
#ANSI_YELLOW="\033[0;38;5;226m"
#ANSI_BYELLOW="\033[1;38;5;226m"
ANSI_YELLOW = "\033[0;33m"
ANSI_BYELLOW = "\033[1;33m"

ANSI_START = "\033["

#Unicode chars
# some possible symbols for prompts 🭬🬛🬗🭬🬛🬃🬗🭬🬛🬃🬗🬏🭀🭋🭨🮋
ARROW_HEAD = ""
SLASH_END = f"{ANSI_RESET_BACK}"
#SLASH_START = ""
SLASH_START = f"{ANSI_GRAY_BACK}"
INVERT_SLASH = False

# Aliases are stored in a global dict
ALIASES={}

# Handlers for streaming events to processes
HANDLERS = { # dicts that will be indexed by numbers
    "rxlog" : {},
    "msgs" : {},
    "chan_data" : {},
    "telemetry" : {},
}
LAST_HANDLER_ID = 0
HANDLER_QUEUE_SIZE = 100

# Timers for repeating commands
TIMERS = {}
LAST_TIMER_ID = 0
CMD_LOCK = asyncio.Lock()

# is the companion supposed to have cli
HAS_CLI_CMD = False

# for sorting and filtering in lc could be used elsewhere
SORTING_CRITERIA = {
    "a": (lambda x: x.get("last_advert", 0), False),
    "A": (lambda x: x.get("last_advert", 0), True),
    "n": (lambda x: x.get("adv_name", ""), False),
    "N": (lambda x: x.get("adv_name", ""), True),
    "t": (lambda x: x.get("type" , 0), False),
    "T": (lambda x: x.get("type" , 0), True),
    "m": (lambda x: x.get("lastmod" , 0), False),
    "M": (lambda x: x.get("lastmod" , 0), True),
    "h": (lambda x: x.get("out_path_len" , 0), False),
    "H": (lambda x: x.get("out_path_len" , 0), True),
    "d": (lambda x: x.get("distance" , 0), False),
    "D": (lambda x: x.get("distance" , 0), True),
    "f": (lambda x: bool(x.get("flags" , 0) & 1), True),
    "F": (lambda x: bool(x.get("flags" , 0) & 1), False),
}

TYPE_MAP = {
    "1": 1, "c": 1, # client
    "2": 2, "r": 2, # repeater
    "3": 3, "o": 3, # room
    "4": 4, "s": 4, # sensor
}

LC_DISPLAY_TYPES = [1, 2, 3, 4]
LC_OUTPUT_FORMAT = "tkah"
LC_SORT_ORDER = ""

LAST_DISCOVERED_NODES = []

def parse_duration(s, unit="s"):
    mult = {"s": 1, "m": 60, "h": 3600, "d": 86400}
    s = str(s).strip()
    if s and s[-1] in mult:
        unit = s[-1]
        s = s[:-1]
    secs = float(s) * mult[unit]
    return secs

def time_ago_from_timestamp (timestamp):
    if timestamp == 0:
        return "0"

    duration = int(time.time()) - timestamp
    in_future=False
    if duration < 0 :
        in_future = True
        duration = -duration
        if duration > 86400: # > 1 day drift
            return ""

    if duration / 86400 >= 1 : # result in days
        days_ago = int(duration/86400)
        if days_ago >= 365:
            time_ago = f"{int(days_ago/365)}y"
        else:
            time_ago = f"{days_ago}d"
    elif duration / 3600 >= 1 : # result in days
        time_ago = f"{int(duration/3600)}h"
    elif duration / 60 >= 1 : # result in min
        time_ago = f"{int(duration/60)}m"
    else :
        time_ago = f"{int(duration)}s"

    if in_future :
        time_ago = "+" + time_ago

    return time_ago

def haversine_distance(coord1, coord2):
    # Radius of the Earth in kilometers (use 3958.8 for miles)
    R = 6371.0

    lat1, lon1 = coord1
    lat2, lon2 = coord2

    # Convert latitude and longitude to radians
    lat1_rad = math.radians(lat1)
    lon1_rad = math.radians(lon1)
    lat2_rad = math.radians(lat2)
    lon2_rad = math.radians(lon2)

    # Differences
    dlat = lat2_rad - lat1_rad
    dlon = lon2_rad - lon1_rad

    # Haversine formula computation
    a = (math.sin(dlat / 2) ** 2 +
         math.cos(lat1_rad) * math.cos(lat2_rad) * math.sin(dlon / 2) ** 2)
    a = min(1.0, max(0.0, a))
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))

    return R * c

def distance_between(contact1, contact2):
    # calculate distance between two contacts (can be mc.self_info)
    coord1 = (contact1['adv_lat'], contact1['adv_lon'])
    coord2 = (contact2['adv_lat'], contact2['adv_lon'])
    return haversine_distance(coord1, coord2)

def enqueue_handler_event(handler_type, payload):
    message = json.dumps(payload) + "\n"
    for handler in HANDLERS[handler_type].values():
        if handler["closed"]:
            continue
        try:
            handler["queue"].put_nowait(message)
        except asyncio.QueueFull:
            logger.warning(f"Handler {handler['id']} queue is full; dropping event")

async def run_timer(mc, timer):
    first = timer["exec"] # -x: first run without waiting for the delay
    while True:
        if first:
            first = False
        else:
            await asyncio.sleep(timer["secs"])
        async with CMD_LOCK:
            base = set_scope.current_scope
            if base is None:
                base = ""
            try:
                if timer["scope"] != base:
                    await set_scope(mc, timer["scope"])
                await process_redirected_line(mc, timer["cmd"], timer["contact"], timer["scope"], None, base, json_output=timer["json"], sink=sys.stdout, stream=timer["stream"])
            except Exception as e:
                logger.error(f"Timer {timer['id']}: {e}")
            finally:
                if timer["scope"] != base:
                    await set_scope(mc, base)

        # n given: count the run and disarm the timer once it is exhausted
        if timer["remaining"] is not None:
            timer["remaining"] -= 1
            if timer["remaining"] <= 0:
                TIMERS.pop(timer["id"], None)
                if timer["fin"]:
                    print(f"Timer {timer['id']} finished")
                return

async def write_handler(handler):
    try:
        while True:
            message = await handler["queue"].get()
            try:
                handler["process"].stdin.write(message.encode())
                await handler["process"].stdin.drain()
            except (BrokenPipeError, ConnectionResetError):
                handler["closed"] = True
                logger.warning(f"Handler {handler['id']} closed its input pipe")
                return
            finally:
                handler["queue"].task_done()
    except asyncio.CancelledError:
        raise

async def relay_handler_output(handler):
    try:
        while chunk := await handler["process"].stdout.read(4096):
            sys.stdout.write(chunk.decode(errors="replace"))
            sys.stdout.flush()
    except asyncio.CancelledError:
        raise

def split_first_token(line):
    lexer = shlex.shlex(line, posix=True)
    lexer.whitespace_split = True

    target = lexer.get_token()
    command = lexer.instream.read().lstrip()

    if target is None or not command:
        raise ValueError ("Expected a target and a command")

    return target, command

def strip_outer_quotes(text):
    if len(text) >= 2 and text[0] in ("'", '"') and text[-1] == text[0]:
        return text[1:-1]
    return text

def split_pipeline(pipeline):
    lines, buf, quote = [], [], None
    escaped = False

    for c in pipeline:
        if escaped:
            buf.append(c)
            escaped = False
        elif c == "\\" and quote != "'":
            buf.append(c)
            escaped = True
        elif quote:
            buf.append(c)
            if c == quote:
                quote = None
        elif c in ('"', "'"):
            quote = c
            buf.append(c)
        elif c == "|":
            lines.append("".join(buf).strip())
            buf = []
        else:
            buf.append(c)
    lines.append("".join(buf).strip())
    return lines

# C0 and C1 control characters, except tab and newline
CONTROL_CHARS = dict.fromkeys(c for c in [*range(0x20), *range(0x80, 0xa0)] if c not in (9, 10))
# fields shown on one line lose those two as well
LINE_CHARS = dict.fromkeys((9, 10))
SINGLE_LINE_KEYS = {"adv_name", "channel_name", "chan_name", "name", "owner",
                    "firmware_version", "scope", "scope_name", "model", "ver", "fw_build"}

def strip_controls(value, single_line=False):
    """ removes control characters from received text, so it can't drive the terminal """
    if isinstance(value, str):
        value = value.translate(CONTROL_CHARS)
        return value.translate(LINE_CHARS) if single_line else value
    if isinstance(value, dict):
        return {k: strip_controls(v, single_line or k in SINGLE_LINE_KEYS)
                for k, v in value.items()}
    if isinstance(value, list):
        return [strip_controls(v, single_line) for v in value]
    return value

def indent_lines(text):
    """ keeps the next lines of a message from looking like new messages """
    return text.replace("\n", "\n    ")

def strip_received_controls(mc):
    """ cleans every event before it reaches any subscriber """
    # what was received while connecting is already stored
    mc._self_info = strip_controls(mc._self_info)
    mc._contacts = strip_controls(mc._contacts)
    mc._pending_contacts = strip_controls(mc._pending_contacts)

    dispatch = mc.dispatcher.dispatch
    async def clean_dispatch(event):
        event.payload = strip_controls(event.payload)
        await dispatch(event)
    mc.dispatcher.dispatch = clean_dispatch

def escape_ansi(line):
    ansi_escape = re.compile(r'(?:\x1B[@-_]|[\x80-\x9F])[0-?]*[ -/]*[@-~]')
    return ansi_escape.sub('', line)

# External values (command output, alias parameters, contact names) must never be
# parsed as meshcli syntax. They are replaced by an opaque token while the line is
# parsed, and restored with expand() only where the argument is finally used.
VALUES = []
TOKEN_RE = re.compile("\ue000([0-9]+)\ue001")

def protect(value):
    if value not in VALUES:
        VALUES.append(value)
    return f"\ue000{VALUES.index(value)}\ue001"

def expand(text):
    def restore(m):
        nb = int(m.group(1))
        return VALUES[nb] if nb < len(VALUES) else m.group(0)
    return TOKEN_RE.sub(restore, text) # single pass, never recursive

def split_output(template, output, sep=None):
    """ Values for the positional placeholders of a `<|` line : one placeholder
        gets the whole output, N placeholders get N fields of it
    """
    fields = [f for _, f, _, _ in string.Formatter().parse(template) if f is not None]
    count = max([fields.count("")] + [int(f) + 1 for f in fields if f.isdigit()]) if fields else 0
    if count < 2:
        return [protect(output.strip())]
    return split_fields(output, count, sep)

def split_fields(output, count, sep=None):
    """ Split output into count values, the last one gets the remainder.
        Without separator, any run of whitespace separates two fields.
    """
    output = output.strip() if sep is None else output.strip("\r\n")
    values = output.split(sep, count - 1)
    if len(values) < count:
        raise IndexError(f"expected {count} fields, got {len(values)}")
    return [protect(v) for v in values]

def program_args(command):
    """ argv for a program to run, its name cannot come from an external value """
    args = shlex.split(command, posix=True)
    if args and TOKEN_RE.search(args[0]):
        raise PermissionError("program name cannot be an external value")
    return [expand(a) for a in args]

class SafeFormatter(string.Formatter):
    def get_value(self, key, args, kwargs):
        if isinstance(key, str) and key not in kwargs:
            return f"{{{key}}}"
        return super().get_value(key, args, kwargs)

    def get_field(self, field_name, args, kwargs):
        if "." in field_name or "[" in field_name:
            raise ValueError(f"Attribute/index access not allowed in format field: {field_name!r}")
        return super().get_field(field_name, args, kwargs)

formatter = SafeFormatter()

def chat_key(x):
    """ key of the contact/channel a msg payload or a contact dict refers to """
    if x is None:
        return None
    if "channel_idx" in x or "chan_nb" in x:
        return f"ch{x.get('channel_idx', x.get('chan_nb'))}"
    return (x.get("pubkey_prefix") or x.get("public_key") or "")[:12] or None

def hidden(k):
    return k is not None and k != process_event_message.current \
        and (process_event_message.focus or k in process_event_message.muted)

def unread_dir(mc):
    return f"{MCCLI_CONFIG_DIR}{mc.self_info['name']}.unread/"

async def flush_unread(mc, json_output=False):
    """ displays (and removes) stored msgs that are not hidden anymore """
    msgs = []
    d = unread_dir(mc)
    counts = unread_counts(mc)
    for n in os.listdir(d) if os.path.isdir(d) else []:
        if n.endswith(".jsonl") and not hidden(n[:-6]):
            with open(d + n) as f:
                msgs += [strip_controls(json.loads(l)) for l in f]
            os.remove(d + n)
            counts.pop(n[:-6], None)
    msgs.sort(key=lambda m: m.get("sender_timestamp", 0))
    out = ""
    for m in msgs:
        out += await process_event_message(mc, SimpleNamespace(type=None, payload=m), json_output)
    return out

def unread_counts(mc, reload=False):
    if reload or process_event_message.unread is None:
        counts = {}
        d = unread_dir(mc)
        for n in os.listdir(d) if os.path.isdir(d) else []:
            if n.endswith(".jsonl"):
                with open(d + n) as f:
                    counts[n[:-6]] = sum(1 for l in f if l.strip())
        process_event_message.unread = counts
    return process_event_message.unread

def unread_indicator():
    n = sum(v for k, v in (process_event_message.unread or {}).items() if hidden(k))
    indicator = ""
    if process_event_message.focus:
        indicator += f"F{'/' if n>0 else ''}"
    if n:
        indicator += f"{n}"
    return "[" + indicator + "]" if indicator else ""

def chat_name(mc, k):
    """ chat key -> displayable name of the contact/channel, the key if unknown """
    if k.startswith("ch"):
        return next((c["channel_name"] for c in getattr(mc, "channels", [])
                     if f"ch{c['channel_idx']}" == k), k)
    ct = mc.get_contact_by_key_prefix(k)
    return ct["adv_name"] if ct else k

async def get_chat_key(mc, name):
    """ contact or channel name (or chN) -> key, None if not found """
    ct = await get_contact_from_arg(mc, name)
    if ct is not None:
        return chat_key(ct)
    name = expand(name)
    if name == "public":
        return "ch0"
    if re.fullmatch(r"ch\d+", name):
        return name
    ch = await get_channel_by_name(mc, name)
    return None if ch is None else f"ch{ch['channel_idx']}"

async def process_event_message(mc, ev, json_output, end="\n"):
    """ display incoming message
    """
    output_str = ""
    if ev is None :
        logger.error("Event does not contain message.")
    elif ev.type == EventType.NO_MORE_MSGS:
        logger.debug("No more messages")
        return output_str
    elif ev.type == EventType.ERROR:
        logger.error(f"Error retrieving messages: {ev.payload}")
        return output_str
    elif hidden(chat_key(ev.payload)): # muted or not focused, keep it for later
        counts = unread_counts(mc) # load before writing, so the new msg is not counted twice
        os.makedirs(unread_dir(mc), exist_ok=True)
        with open(f"{unread_dir(mc)}{chat_key(ev.payload)}.jsonl", "a") as f:
            f.write(json.dumps(ev.payload) + "\n")
        counts[chat_key(ev.payload)] = counts.get(chat_key(ev.payload), 0) + 1
    elif json_output :
        output_str += json.dumps(ev.payload) + end
    else :
        await mc.ensure_contacts()
        data = ev.payload

        path_str = ""

        if "sender_timestamp" in data\
                and process_event_message.timestamp != ""\
                and process_event_message.timestamp != "off":
            ts = data["sender_timestamp"]
            if process_event_message.timestamp == "on":
                if (abs(time.time()-ts) < 86400):
                    fmt = "%H:%M"
                else:
                    fmt = "%y-%m-%d %H:%M"
            else:
                fmt = process_event_message.timestamp
            path_str += f'{datetime.datetime.fromtimestamp(ts).strftime(fmt)},'

        if data['path_len'] == 255 :
            path_str += "D"
        else :
            path_str += f"{data['path_len']}"
        if "SNR" in data and process_event_message.print_snr:
            path_str = path_str + f",{data['SNR']}dB"

        if process_event_message.print_scope and 'scope' in data and data['scope']:
            path_str = path_str + f",{data['scope']}"

        if ('type' in data and data['type'] == "PRIV") :
            ct = mc.get_contact_by_key_prefix(data['pubkey_prefix'])
            if ct is None:
                logger.debug(f"Unknown contact with pubkey prefix: {data['pubkey_prefix']}")
                name = data["pubkey_prefix"]
            else:
                name = ct["adv_name"]
                process_event_message.last_node=ct

            if ct is None: # Unknown
                disp = f"{ANSI_RED}"
            elif ct["type"] == 4 : # sensor
                disp = f"{ANSI_YELLOW}"
            elif ct["type"] == 3 : # room
                disp = f"{ANSI_CYAN}"
            elif ct["type"] == 2 : # repeater
                disp = f"{ANSI_MAGENTA}"
            else:
                disp = f"{ANSI_BLUE}"
            disp = disp + f"{name}"
            if 'signature' in data:
                sender = mc.get_contact_by_key_prefix(data['signature'])
                if sender is None:
                    disp = disp + f"/{ANSI_RED}{data['signature']}"
                else:
                    disp = disp + f"/{ANSI_BLUE}{sender['adv_name']}"
            disp = disp + f" {ANSI_ORANGE}({path_str})"
            if data["txt_type"] == 1:
                disp = disp + f"{ANSI_LIGHT_GRAY}"
            else:
                disp = disp + f"{ANSI_END}"
            disp = disp + f": {indent_lines(data['text'])}"

            if not process_event_message.color:
                disp = escape_ansi(disp)

            output_str += disp + end

        elif ('type' in data and data['type'] == "CHAN") :
            path_str = f"{ANSI_YELLOW}({path_str}){ANSI_END}"
            if data['channel_idx'] < len(getattr(mc, "channels", [])):
                ch_name = mc.channels[data['channel_idx']]['channel_name']
                disp = f"{ANSI_GREEN}{ch_name} {path_str}"
                process_event_message.last_node = {"adv_name" : ch_name, "type" : 0, "chan_nb" : data['channel_idx']}
            elif data["channel_idx"] == 0: #public
                disp = f"{ANSI_GREEN}public {path_str}"
                process_event_message.last_node = {"adv_name" : "public", "type" : 0, "chan_nb" : 0}
            else :
                disp = f"{ANSI_GREEN}ch{data['channel_idx']} {path_str}"
                process_event_message.last_node = {"adv_name" : f"ch{data['channel_idx']}", "type" : 0, "chan_nb" : data['channel_idx']}
            disp = disp + f"{ANSI_END}"
            disp = disp + f": {indent_lines(data['text'])}"

            if not process_event_message.color:
                disp = escape_ansi(disp)

            output_str += disp + end

        elif ('type' in data and data['type'] == "DATA") :
            if process_event_message.display_channel_data:
                path_str = f"{ANSI_YELLOW}({path_str}){ANSI_END}"
                if data["channel_idx"] < len(getattr(mc, "channels", [])):
                    ch_name = mc.channels[data['channel_idx']]['channel_name']
                    disp = f"{ANSI_GREEN}{ch_name} {path_str}"
                    process_event_message.last_node = {"adv_name" : ch_name, "type" : 0, "chan_nb" : data['channel_idx']}
                elif data["channel_idx"] == 0: #public
                    disp = f"{ANSI_GREEN}public {path_str}"
                    process_event_message.last_node = {"adv_name" : "public", "type" : 0, "chan_nb" : 0}
                else :
                    disp = f"{ANSI_GREEN}ch{data['channel_idx']} {path_str}"
                    process_event_message.last_node = {"adv_name" : f"ch{data['channel_idx']}", "type" : 0, "chan_nb" : data['channel_idx']}
                disp = disp + f"{ANSI_END} "
                disp += json.dumps(ev.payload)

                output_str += disp + end

        else:
            output_str += json.dumps(ev.payload) + end
    return output_str
process_event_message.print_snr=False
process_event_message.color=True
process_event_message.last_node=None
process_event_message.display_channel_data=True
process_event_message.timestamp=""
process_event_message.muted=set()
process_event_message.unread=None
process_event_message.focus=False
process_event_message.current=None
process_event_message.print_scope=False

async def handle_log_rx(event):
    mc = handle_log_rx.mc

    payload_type = event.payload["payload_type"]

    if payload_type == 0x05: # flood msg / channel
        if handle_log_rx.channel_echoes:

            if "chan_name" in event.payload:
                chan_name = event.payload["chan_name"]
            else:
                chan_name = ""

            if "message" in event.payload :
                message = event.payload["message"]
            elif handle_log_rx.echo_unk_chans or chan_name != "":
                if chan_name == "":
                    chan_name = event.payload["chan_hash"]
                if "crypted" in event.payload:
                    message = event.payload["crypted"]
                else:
                    message = "-- unhandled --"

            if chan_name != "" :
                width = shutil.get_terminal_size(fallback=(80, 24)).columns
                cars = width - 13 - len(event.payload["path"]) - len(chan_name) - 1
                dispmsg = message.replace("\n","")[0:cars]
                txt = f"{ANSI_LIGHT_GRAY}{chan_name} {ANSI_DGREEN}{dispmsg+(cars-len(dispmsg))*' '} {ANSI_START}{width-11-len(event.payload['path'])}G{ANSI_YELLOW}[{event.payload['path']}]{ANSI_LIGHT_GRAY}{event.payload['snr']:6,.2f}{event.payload['rssi']:4}{ANSI_END}"

                print(txt)

    elif payload_type == 0x04: # Advert
        if handle_log_rx.advert_echoes:

            adv_key = event.payload["adv_key"]
            adv_timestamp = event.payload["adv_timestamp"]
            signature = event.payload["signature"]
            flags = event.payload["adv_flags"]
            adv_type = event.payload["adv_type"]
            adv_lat = event.payload["adv_lat"] if "adv_lat" in event.payload else None
            adv_lon = event.payload["adv_lon"] if "adv_lon" in event.payload else None
            adv_feat1 = event.payload["adv_feat1"] if "adv_feat1" in event.payload else None
            adv_feat2 = event.payload["adv_feat2"] if "adv_feat2" in event.payload else None

            if "adv_name" in event.payload:
                adv_name = event.payload["adv_name"]
            else:
                # try to get the name from the contact
                ct = handle_log_rx.mc.get_contact_by_key_prefix(adv_key)
                if ct is None:
                    adv_name = adv_key[0:12]
                else:
                    adv_name = ct["adv_name"]

            ts_str = ""
            if process_event_message.timestamp != "" and process_event_message.timestamp != "off":
                ts = adv_timestamp
                if process_event_message.timestamp == "on":
                    if (abs(time.time()-ts) < 86400):
                        fmt = "%H:%M"
                    else:
                        fmt = "%y-%m-%d %H:%M"
                else:
                    fmt = process_event_message.timestamp
                ts_str = f' at {datetime.datetime.fromtimestamp(ts).strftime(fmt)}'

            txt = f"{ANSI_LIGHT_GRAY}Advert for{ANSI_END} {adv_name}{ANSI_GREEN}/{CONTACT_TYPENAMES[adv_type]}{ts_str}{ANSI_END}"
            if not adv_lat is None:
                txt += f" {ANSI_LIGHT_GRAY}coords: {adv_lat},{adv_lon}"
            txt += f" {ANSI_YELLOW}path: [{event.payload['path']}] {ANSI_LIGHT_GRAY}snr: {event.payload['snr']:.2f}dB{ANSI_END}"

            print(txt)

    event.payload["pkt_payload"] = event.payload["pkt_payload"].hex() # convert for json serialization

    if handle_log_rx.json_log_rx: # json mode ... raw dump
        msg = json.dumps(event.payload)
        print(msg)

    enqueue_handler_event("rxlog", event.payload)

handle_log_rx.json_log_rx = False
handle_log_rx.channel_echoes = False
handle_log_rx.advert_echoes = False
handle_log_rx.mc = None
handle_log_rx.echo_unk_chans=False

async def handle_telemetry(event):
    enqueue_handler_event("telemetry", event.payload)

async def handle_advert(event):
    if not handle_advert.print_adverts:
        return

    if handle_message.json_output:
        msg = json.dumps({"event": "advert", "public_key" : event.payload["public_key"]})
    else:
        key = event.payload["public_key"]
        contact = handle_advert.mc.get_contact_by_key_prefix(key)
        name = "<Unknown Contact>"

        if not contact is None :
            name = contact["adv_name"]

        msg = f"Got advert from {name} [{key}]"

    print(msg)

handle_advert.print_adverts=False
handle_advert.mc=None

async def handle_path_update(event):
    if not handle_path_update.print_path_updates:
        return

    if handle_message.json_output:
        msg = json.dumps({"event": "path_update", "public_key" : event.payload["public_key"]})
    else:
        key = event.payload["public_key"]
        contact = handle_path_update.mc.get_contact_by_key_prefix(key)
        name = "<Unknown Contact>"

        if not contact is None :
            name = contact["adv_name"]

        msg = f"Got path update for {name} [{key}]"

    print(msg)
handle_path_update.print_path_updates=False
handle_path_update.mc=None

async def handle_new_contact(event):
    if not handle_new_contact.print_new_contacts:
        return

    if handle_message.json_output:
        msg = json.dumps({"event": "new_contact", "contact" : event.payload})
    else:
        key = event.payload["public_key"]
        name = event.payload["adv_name"]

        msg = f"New pending contact {name} [{key}]"

    print(msg)
handle_new_contact.print_new_contacts=False

async def log_message(mc, msg):
    if log_message.file is None:
        return

    if "type" in msg and msg["type"] != "DATA":
        if msg["type"] == "PRIV" :
            ct = mc.get_contact_by_key_prefix(msg['pubkey_prefix'])
            if ct is None:
                msg["name"] = msg["pubkey_prefix"]
                msg["sender"] = msg["pubkey_prefix"]
            else:
                msg["name"] = ct["adv_name"]
                msg["sender"] = ct["adv_name"]
        elif msg["type"] == "CHAN" :
            if msg['channel_idx'] < len(getattr(mc, 'channels', [])) :
                msg["sender"] = mc.channels[msg['channel_idx']]["channel_name"]
            else:
                msg["sender"] = f"channel {msg['channel_idx']}"
            msg["name"] = msg["sender"]
        msg["timestamp"] = int(time.time())
    
        with open(log_message.file, "a") as logfile:
            logfile.write(json.dumps(msg) + "\n")

log_message.file=None

async def handle_message(event):
    """ Process incoming message events """
    if handle_message.display :
        print(await process_event_message(handle_message.mc, event,
                                json_output=handle_message.json_output), end="")
    await log_message(handle_message.mc, event.payload.copy())

    pld = event.payload
    if "type" in pld and pld["type"] == "DATA":
        enqueue_handler_event("chan_data", event.payload)
    else:
        enqueue_handler_event("msgs", event.payload)

handle_message.json_output=False
handle_message.mc=None
handle_message.display=True

async def subscribe_to_msgs(mc, json_output=False):
    """ Subscribe to incoming messages """
    global PS, CS, DS
    await mc.ensure_contacts()
    handle_message.json_output = json_output
    # Subscribe to private messages
    if PS is None :
        PS = mc.subscribe(EventType.CONTACT_MSG_RECV, handle_message)
    # Subscribe to channel messages
    if CS is None :
        CS = mc.subscribe(EventType.CHANNEL_MSG_RECV, handle_message)
    # Subscribe to channel data
    if DS is None :
        DS = mc.subscribe(EventType.CHANNEL_DATA_RECV, handle_message)
    await mc.start_auto_message_fetching()

# redefine get_completion to let user put symbols in first item
# and handle navigating in path ...
class MyNestedCompleter(NestedCompleter):
    def get_completions( self, document, complete_event):
        txt = document.text_before_cursor.lstrip()
        if not " " in txt:
            if txt != "" and txt[0] == "/" and txt.count("/") == 1:
                opts = []
                for k in self.options.keys():
                    if k[0] == "/" :
                        v = "/" + k.split("/")[1] #+ ("/" if k.count("/") == 2 else "")
                        if v not in opts:
                            opts.append(v)
            else:
                opts = self.options.keys()
            completer = WordCompleter(
                opts, ignore_case=self.ignore_case,
                pattern=re.compile(r"([a-zA-Z0-9_\\/\#\?@\.]+|[^a-zA-Z0-9_\s\#\?@\.]+)"))
            yield from completer.get_completions(document, complete_event)
        else: # normal behavior for remainder
            yield from super().get_completions(document, complete_event)

class OptionsCompleter(Completer):
    def __init__(self, options, then=None):
        self.options = list(options)
        if isinstance(then, dict):
            then = NestedCompleter.from_nested_dict(then)
        self.then = then

    def get_completions(self, document, complete_event):
        words = document.text_before_cursor.split(" ")
        current = words[-1]
        done = [w for w in words[:-1] if w]

        n = 0 # leading words that are options
        while n < len(done) and done[n].startswith("-"):
            n += 1

        if n == len(done) and (current == "" or current.startswith("-")):
            used = {w[:2] for w in done}
            for o in self.options:
                if o[:2] not in used and o.startswith(current):
                    yield Completion(o, start_position=-len(current))

        if self.then is not None and not current.startswith("-"):
            rest = " ".join(done[n:] + [current])
            yield from self.then.get_completions(Document(rest, len(rest)), complete_event)


def make_completion_dict(contacts, pending=None, to=None, channels=None):
    pending = pending or {}
    contact_list = {}
    pending_list = {}
    discovered_list = {}
    to_list = {}

    to_list["~"] = None
    to_list["/"] = None
    if not process_event_message.last_node is None:
        to_list["!"] = None
    to_list[".."] = None

    it = iter(contacts.items())
    for c in it :
        contact_list[c[1]['adv_name']] = None

    pit = iter(pending.items())
    for c in pit :
        pending_list[c[1]['adv_name']] = None

    pit = iter(pending.items())
    for c in pit :
        pending_list[c[1]['public_key']] = None

    for n in LAST_DISCOVERED_NODES:
        discovered_list[n['pubkey'][:16]] = None 
    to_list.update(contact_list)

    to_list["ch"] = None
    to_list["ch0"] = None

    if not channels is None:
        for c in channels :
            if c["channel_name"] != "":
                to_list[c["channel_name"]] = None

    completion_list = {
        "to" : to_list,
        "/to" : to_list,
    }

    root_completion_list = {
        "public" : None,
        "chan" : None,
        "chan_data" : OptionsCompleter(["-p"]),
        "ver" : None,
        "infos" : None,
        "advert" : None,
        "floodadv" : None,
        "cli" : None,
        "msg" : contact_list,
        "mute" : to_list,
        "unmute" : to_list,
        "focus" : None,
        "unfocus" : None,
        "unread" : None,
        "wait_ack" : None,
        "time" : None,
        "clock" : {"sync" : None},
        "reboot" : None,
        "card" : None,
        "upload_card" : None,
        "contacts": OptionsCompleter(["-s", "-f", "-t", "-b", "-q", "-l"]),
        "lc": OptionsCompleter(["-s", "-f", "-t", "-b", "-q", "-l"]),
        "pending_contacts": None,
        "add_pending": pending_list,
        "flush_pending": None,
        "contact_info": contact_list,
        "export_contact" : contact_list,
        "upload_contact" : contact_list,
        "share_contact" : contact_list,
        "path": contact_list,
        "disc_path" : contact_list,
        "advert_path" : contact_list | pending_list,
        "node_discover": OptionsCompleter(["-f", "-tall", "-tsens", "-trep", "-tcomp", "-troom", "-tcli"]),
        "list_discovered": None,
        "add_discovered": OptionsCompleter(["-a", "-n"], then=discovered_list),
        "trace" : None,
        "reset_path" : contact_list,
        "change_path" : contact_list,
        "change_flags" : contact_list,
        "remove_contact" : contact_list,
        "add_contact" : {"key type name":None},
        "reset_advert_time" : contact_list,
        "import_contact" : {"meshcore://":None},
        "reload_contacts" : None,
        "aliases" : None,
        "aliases_load" : None,
        "alias" : None,
        "handler_attach": {"rxlog":None, "msgs":None, "chan_data":None, "telemetry":None},
        "handler_detach": None,
        "handlers": None,
        "timer": OptionsCompleter(["-j", "-x", "-n", "-c", "-s", "-u", "-f"]),
        "timer_cancel": None,
        "timers": None,
        "login" : contact_list,
        "cmd" : contact_list,
        "req_status" : contact_list,
        "req_neighbours": contact_list,
        "logout" : contact_list,
        "req_telemetry" : contact_list,
        "sub_telemetry" : contact_list,
        "unsub_telemetry" : contact_list,
        "req_binary" : contact_list,
        "req_mma" : contact_list,
        "req_owner" : contact_list,
        "req_owner_info" : contact_list,
        "req_regions" : contact_list,
        "req_clock" : contact_list,
        "self_telemetry" : None,
        "get_channel": None,
        "set_channel": None,
        "add_channel": None,
        "get_channels": None,
        "remove_channel": None,
        "apply_to": None,
        "at": None,
        "scope": None,
        "add_known_scopes": None,
        "send_raw": None,
        "gps" : {"on":None,"off":None,"sync":None,"once":None,"diag":None,"fix":None,"fix_stats":None,"period":None,
        },
        "set" : {
            "name" : None,
            "pin" : None,
            "radio" : {",,,":None, "f,bw,sf,cr":None},
            "tx" : None,
            "freq": None,
            "tuning" : {",", "af,tx_d"},
            "lat" : None,
            "lon" : None,
            "coords" : None,
            "private_key": None,
            "print_snr" : {"on":None, "off": None},
            "print_scope" : {"on":None, "off": None},
            "focus" : {"on":None, "off": None, "toggle": None},
            "print_timestamp" : {"on":None, "off": None, "%Y:%M":None},
            "json_msgs" : {"on":None, "off": None},
            "color" : {"on":None, "off":None},
            "lc_output_format":None,
            "lc_sort_order":None,
            "print_adverts" : {"on":None, "off":None},
            "display_channel_data" : {"on":None, "off":None},
            "json_log_rx" : {"on":None, "off":None},
            "channel_echoes" : {"on":None, "off":None},
            "advert_echoes" : {"on":None, "off":None},
            "echo_unk_chans" : {"on":None, "off":None},
            "print_new_contacts" : {"on": None, "off":None},
            "print_path_updates" : {"on":None,"off":None},
            "classic_prompt" : {"on" : None, "off":None},
            "manual_add_contacts" : {"on" : None, "off":None},
            "autoadd_config" : None,
            "telemetry_mode_base" : {"always" : None, "device":None, "never":None},
            "telemetry_mode_loc" : {"always" : None, "device":None, "never":None},
            "telemetry_mode_env" : {"always" : None, "device":None, "never":None},
            "advert_loc_policy" : {"none" : None, "share" : None},
            "auto_update_contacts" : {"on":None, "off":None},
            "multi_acks" : {"on": None, "off":None},
            "max_attempts" : None,
            "max_flood_attempts" : None,
            "flood_after" : None,
            "path_hash_mode":{"0":None, "1":None, "2":None},
            "path.hash.mode":{"0":None, "1":None, "2":None},
            "default_scope": None,
            "tz.offset": None,
            "radio.rxgain": None,
            "radio.fem.rxgain": None,
            "radio.fem.txgain": None,
            "dutycycle": None,
            "int.thresh": None,
            "cad": None,
            "agc.reset.interval": None,
            "multi.acks": None,
            "pin": None,
            "wifi.ssid": None,
            "wifi.pwd": None,
            "wifi.enabled" : {"0": None, "1": None,},
            "ui.show_clock": None,
            "ui.auto_off_delay": None,
            "ui.backlight_delay": None,
            "ui.backlight_on_keys": None,
            "ui.backlight_on_msgs": None,
            "ui.auto_off_blank": None,
            "ui.max_partial": None,
            "ui.nd_name": None,
            "ui.gps_action": {"toggle":None, "once":None,},
        },
        "get" : {"name":None,
            "bat":None,
            "fstats": None,
            "radio":None,
            "tx":None,
            "coords":None,
            "lat":None,
            "lon":None,
            "private_key":None,
            "print_snr":None,
            "print_scope":None,
            "focus":None,
            "print_timestamp":None,
            "json_msgs":None,
            "color":None,
            "display_channel_data":None,
            "lc_output_format":None,
            "lc_sort_order":None,
            "print_adverts":None,
            "json_log_rx":None,
            "channel_echoes":None,
            "advert_echoes":None,
            "echo_unk_chans":None,
            "print_path_updates":None,
            "print_new_contacts":None,
            "classic_prompt":None,
            "manual_add_contacts":None,
            "autoadd_config":None,
            "telemetry_mode_base":None,
            "telemetry_mode_loc":None,
            "telemetry_mode_env":None,
            "advert_loc_policy":None,
            "auto_update_contacts":None,
            "multi_acks":None,
            "max_attempts":None,
            "max_flood_attempts":None,
            "flood_after":None,
            "custom":None,
            "stats":None,
            "status":None,
            "stats_core":None,
            "stats_radio":None,
            "stats_packets":None,
            "allowed_repeat_freq":None,
            "path_hash_mode":None,
            "path.hash.mode":None,
            "default_scope":None,
            "tz.offset": None,
            "radio.rxgain": None,
            "radio.fem.rxgain": None,
            "radio.fem.txgain": None,
            "dutycycle": None,
            "int.thresh": None,
            "cad": None,
            "agc.reset.interval": None,
            "multi.acks": None,
            "pin": None,
            "wifi.status": None,
            "wifi.ssid": None,
            "wifi.pwd": None,
            "wifi.enabled": None,
            "ui.show_clock": None,
            "ui.auto_off_delay": None,
            "ui.backlight_delay": None,
            "ui.backlight_on_keys": None,
            "ui.backlight_on_msgs": None,
            "ui.auto_off_blank": None,
            "ui.max_partial": None,
        },
        "?get":None,
        "?set":None,
        "?scope":None,
        "?contact_info":None,
        "?apply_to":None,
        "?timer":None,
        "?at":None,
        "?lc":None,
        "?node_discover":None,
        "?nd":None,
        "?pending_contacts":None,
        "?add_pending":None,
        "?flush_pending":None,
        "?get_channels":None,
        "?set_channel":None,
        "?get_channel":None,
        "?set_channel":None,
        "?add_channel":None,
        "?remove_channel":None,
        "?path":None,
        "?change_path":None,
        "?trace":None,
        "?alias":None,
        "?add_contact":None
    }

    contact_completion_list = {
        "contact_info": None,
        "contact_name": None,
        "contact_key": None,
        "contact_type": None,
        "contact_lastmod": None,
        "export_contact" : None,
        "share_contact" : None,
        "upload_contact" : None,
        "path": None,
        "disc_path": None,
        "advert_path": None,
        "trace": None,
        "dtrace": None,
        "reset_path" : None,
        "change_path" : None,
        "change_flags" : None,
        "reset_advert_time" : None,
        "req_telemetry" : None,
        "sub_telemetry" : None,
        "unsub_telemetry" : None,
        "req_binary" : None,
        "forget_password" : None,
        "timer" : OptionsCompleter(["-j", "-x", "-n", "-s", "-u", "-f"]),
    }

    client_completion_list = dict(contact_completion_list)
    client_completion_list.update({
        "get" : { "timeout":None, },
        "set" : { "timeout":None, },
    })

    repeater_completion_list = dict(contact_completion_list)
    repeater_completion_list.update({
        "login" : None,
        "logout" : None,
        "req_status" : None,
        "req_neighbours": None,
        "cmd" : None,
        "ver" : None,
        "advert" : None,
        "time" : None,
        "clock" : {"sync" : None},
        "reboot" : None,
        "clkreboot":None,
        "start ota" : None,
        "password" : None,
        "neighbors" : None,
        "neighbor.remove": contact_list,
        "discover.neighbors": None,
        "req_acl":None,
        "req_owner" :None,
        "req_owner_info" : None,
        "req_regions" :None,
        "req_clock" :None,
        "setperm":contact_list,
        "region" : {"get":None, "allowf": None, "denyf": None, "put": None, "remove": None, "save": None, "home": None},
        "gps" : {"on":None,"off":None,"sync":None,"once":None,"diag":None,"fix":None,"fix_stats":None,"period":None,
            "setloc":None,
            "advert" : {"none": None, "share": None, "prefs": None},
        },
        "powersaving" : {"on":None,"off":None},
        "sensor": {"list": None, "set": {"gps": None}, "get": {"gps": None}},
        "get" : {"name" : None,
            "role":None,
            "radio" : None,
            "freq":None,
            "tx":None,
            "af" : None,
            "repeat" : None,
            "allow.read.only" : None,
            "flood.advert.interval" : None,
            "flood.max":None,
            "advert.interval" : None,
            "advert.loc" : None,
            "guest.password" : None,
            "owner.info":None,
            "rxdelay": None,
            "txdelay": None,
            "direct.tx_delay":None,
            "public.key":None,
            "lat" : None,
            "lon" : None,
            "telemetry" : None,
            "status" : None,
            "timeout" : None,
            "acl":None,
            "bridge.enabled":None,
            "bridge.delay":None,
            "bridge.source":None,
            "bridge.baud":None,
            "bridge.secret":None,
            "bridge.type":None,
            "path.hash.mode":None,
            },
        "set" : {"name" : None,
            "radio" : {",,,":None, "f,bw,sf,cr": None},
            "freq" : None,
            "tx" : None,
            "af": None,
            "repeat" : {"on": None, "off": None},
            "flood.advert.interval" : None,
            "flood.max" : None,
            "advert.interval" : None,
            "advert.loc" : {"none": None, "shared": None, "prefs": None},
            "guest.password" : None,
            "owner.info":None,
            "allow.read.only" : {"on": None, "off": None},
            "rxdelay" : None,
            "txdelay": None,
            "direct.txdelay" : None,
            "lat" : None,
            "lon" : None,
            "timeout" : None,
            "perm":contact_list,
            "bridge.enabled":{"on": None, "off": None},
            "bridge.delay":None,
            "bridge.source":None,
            "bridge.baud":None,
            "bridge.secret":None,
            "path.hash.mode":{"0": None, "1": None, "2": None},
            },
        "erase": None,
        "log" : {"start" : None, "stop" : None, "erase" : None}
    })

    sensor_completion_list = dict(repeater_completion_list)
    sensor_completion_list.update({"req_mma":{"begin end":None}})
    sensor_completion_list["get"].update({ "mma":None, })

    if to is None :
        completion_list.update(dict(root_completion_list))
        completion_list["set"].update(make_completion_dict.custom_vars)
        completion_list["get"].update(make_completion_dict.custom_vars)
        root_alias_completion_list = {}
        for k,v in ALIASES.items():
            root_alias_completion_list[k]=None
        completion_list["alias"]=root_alias_completion_list
    else :
        completion_list.update({
            "send" : None,
        })
        if to['type'] == 1 :
            completion_list.update(client_completion_list)
        if to['type'] == 2 or to['type'] == 3 : # repeaters and room servers
            completion_list.update(repeater_completion_list)
        if (to['type'] == 4) : #specific to sensors
            completion_list.update(sensor_completion_list)

    aliases_completion_list = {}
    for k,v in ALIASES.items():
        aliases_completion_list["@"+k]=None

    completion_list.update(aliases_completion_list)

    slash_root_completion_list = {}
    for k,v in root_completion_list.items():
        slash_root_completion_list["/"+k]=v

    completion_list.update(slash_root_completion_list)

    slash_contacts_completion_list = {}
    for k,v in contacts.items():
        d={}
        if v["type"] == 1:
            l = client_completion_list
        elif v["type"] == 2 or v["type"] == 3:
            l = repeater_completion_list
        elif v["type"] == 4:
            l = sensor_completion_list

        for kk, vv in l.items():
            d["/" + v["adv_name"] + "/" + kk] = vv

        slash_contacts_completion_list.update(d)

    completion_list.update(slash_contacts_completion_list)

    slash_chan_completion_list = {}
    if not channels is None:
        for c in channels :
            if c["channel_name"] != "":
                slash_chan_completion_list["/" + c["channel_name"]] = None

    completion_list.update(slash_chan_completion_list)

    completion_list.update({
        "script" : None,
        "quit" : None
    })

    return completion_list
make_completion_dict.custom_vars = {}

def has_placeholder(template_string, name):
    parsed_blocks = string.Formatter().parse(template_string)
    return any(field_name == name for _, field_name, _, _ in parsed_blocks)

async def interactive_loop(mc, to=None, json_output=False) :
    print("""Interactive mode, most commands from terminal chat should work.
Use \"to\" to select recipient, use Tab to complete name ...
Some cmds have an help accessible with ?<cmd>. Do ?[Tab] to get a list.
\"quit\", \"q\", CTRL+D will end interactive mode""")

    contact = to
    prev_contact = None
    scope = await set_scope(mc, "") #reset scope
    prev_scope = scope
    sink = sys.stdout

    await get_contacts(mc, anim=True)
    await get_channels(mc, anim=True)

    # display stored msgs that are not hidden (after cmds, before sync)
    process_event_message.current = chat_key(contact)
    print(await flush_unread(mc, json_output), end="")

    # Call sync_msg before going further so there is no issue when scrolling
    # long list of msgs
    await process_cmds(mc, ["sync_msgs"], json_output=json_output, sink=sink)

    await subscribe_to_msgs(mc, json_output=json_output)

    try:
        if os.path.isdir(MCCLI_CONFIG_DIR) :
            our_history = FileHistory(MCCLI_HISTORY_FILE)
        else:
            our_history = None

        # beware, mouse support breaks mouse scroll ...
        session = PromptSession(history=our_history,
                                wrap_lines=True,
                                mouse_support=False,
                                complete_style=CompleteStyle.MULTI_COLUMN)

        bindings = KeyBindings()

        res = await mc.commands.get_custom_vars()
        cv = []
        if res.type != EventType.ERROR :
            cv = list(res.payload.keys())
        make_completion_dict.custom_vars = {k:None for k in cv}

        # Add our own key binding.
        @bindings.add("escape")
        def _(event):
            event.app.current_buffer.cancel_completion()

        last_ack = True
        while True:
            # reset sink to stdout
            sink = sys.stdout

            color = process_event_message.color
            classic = interactive_loop.classic or not color

            if classic:
                prompt = ""
            else:
                prompt = f"{ANSI_INVERT}"

            prompt = prompt + f"{ANSI_BGRAY}"
            prompt += unread_indicator()
            prompt = prompt + f"{mc.self_info['name']}"
            if contact is None: # display scope
                if not scope is None and scope != "" :
                    prompt = prompt + f"|{scope}"

            if contact is None :
                if classic :
                    prompt = prompt + ">"
                else :
                    prompt = prompt + f"{ANSI_NORMAL}{ARROW_HEAD}"
            else:
                if classic :
                    prompt = prompt + "/"
                else :
                    if INVERT_SLASH:
                        prompt = prompt + f"{ANSI_INVERT}"
                    else:
                        prompt = prompt + f"{ANSI_NORMAL}"
                    prompt = prompt + f"{SLASH_START}"
                if not last_ack:
                    prompt = prompt + f"{ANSI_BRED}"
                    if classic :
                        prompt = prompt + "!"
                elif contact["type"] == 4 : # sensor
                    prompt = prompt + f"{ANSI_BYELLOW}"
                elif contact["type"] == 3 : # room server
                    prompt = prompt + f"{ANSI_BCYAN}"
                elif contact["type"] == 2 :
                    prompt = prompt + f"{ANSI_BMAGENTA}"
                elif contact["type"] == 0 : # public channel
                    prompt = prompt + f"{ANSI_BGREEN}"
                else :
                    prompt = prompt + f"{ANSI_BBLUE}"
                if not classic:
                    prompt = prompt + f"{SLASH_END}"
                    prompt = prompt + f"{ANSI_INVERT}"

                prompt = prompt + f"{contact['adv_name']}"
                if contact["type"] == 0 or contact["out_path_len"]==-1:
                    if not scope is None and scope != "" :
                        prompt = prompt + f"|{scope}"
                else: # display path to dest or 0 if 0 hop
                    if contact["out_path_len"] == 0:
                        prompt = prompt + f"|0"
                    else:
                        path = contact['out_path']
                        plen = contact['out_path_len']
                        phs = contact['out_path_hash_mode'] + 1
                        path_str = path[:2]
                        for i in range(1,plen):
                            path_str = path_str + path[i*phs*2:i*2*phs+2]
                        prompt = prompt + "|" + path_str

                if classic :
                    prompt = prompt + f"{ANSI_NORMAL}>"
                else:
                    prompt = prompt + f"{ANSI_NORMAL}{ARROW_HEAD}"

                prompt = prompt + f"{ANSI_END}"

            prompt = prompt + " "
            if not color :
                prompt=escape_ansi(prompt)

            session.app.ttimeoutlen = 0.2
            session.app.timeoutlen = 0.2

            completer = MyNestedCompleter.from_nested_dict(
                            make_completion_dict(mc.contacts,
                                    mc.pending_contacts,
                                    to=contact,
                                    channels = mc.channels))

            with patch_stdout(raw=True):
                line = await session.prompt_async(ANSI(prompt),
                                              complete_while_typing=False,
                                              completer=completer,
                                              key_bindings=bindings)

            line = line.strip()

            if line == "" : # blank line
                continue

            if line.startswith("?") :
                get_help_for(line[1:], context="chat")
                continue

            if line == "quit" or line == "q" or line == "/quit" or line == "/q" :
                break

            jo = json_output
            if line.startswith(".") : # toggle json-output for this loop
                jo = True
                line = line[1:].strip()

            try:
                async with CMD_LOCK:
                    scope = await set_scope(mc, scope) # reset scope (if changed)
                    (new_contact, new_scope, last_ack) = await process_redirected_line(mc, line, contact, scope, prev_contact, prev_scope, json_output=jo, sink=sink)
            except Exception as e:
                logger.error(f"Unexpected error: {e}")
                logger.debug(traceback.format_exc())
                continue

            if new_contact != contact :
                prev_contact = contact
                contact = new_contact
                process_event_message.current = chat_key(contact)
                print(await flush_unread(mc, json_output), end="")

            if new_scope != scope :
                prev_scope = scope
                scope = new_scope

    except (EOFError, KeyboardInterrupt):
        sink.write("Exiting cli\n")
        sink.flush()
    except asyncio.CancelledError:
        # Handle task cancellation from KeyboardInterrupt in asyncio.run()
        sink.write("Exiting cli\n")
        sink.flush()
    finally:
        for nb in list(TIMERS):
            TIMERS.pop(nb)["task"].cancel()

if platform.system() == "Darwin" or platform.system() == "Windows":
    interactive_loop.classic = True
else:
    interactive_loop.classic = False

async def process_redirected_line(mc, line, contact=None, scope="*", prev_contact=None, prev_scope="*", json_output=False, sink=sys.stdout, end="\n", stream=True):
    if line.startswith("@") and line[1:2].isalnum(): # alias => replace and resolve parameters
        try:
            args = shlex.split(line[1:])
            alias = ALIASES[args[0]]

            if has_placeholder(alias, "c"):
                if not contact is None and contact["type"] > 0:
                    keywords = {"c": protect(contact['adv_name'])}
                    pargs = args[1:]
                else:
                    keywords = {"c": protect(args[1])}
                    pargs = args[2:]
            else:
                keywords = {}
                pargs = args[1:]

            line = formatter.format(alias, *map(protect, pargs), **keywords)
        except (IndexError, KeyError, ValueError) as e:
            logger.error(f"Error {e}")
            return contact, scope, True

    new_contact = contact
    new_scope = scope
    last_ack = True

    if line.startswith(">>") : # append to-file redirection
        line = line[2:].strip()
        try:
            fp, mcline = split_first_token(line)
            fp = os.path.expanduser(expand(fp))
            with open(fp, "a") as file:
                (new_contact, new_scope, last_ack) = await process_redirected_line(mc, mcline, contact, scope, prev_contact, prev_scope, json_output=json_output, sink=file)
        except ValueError:
            logger.error("Couldn't parse filename")
        except OSError as e:
            logger.error(f"Cannot append to file: {e}")

    elif line.startswith(">") : # to-file redirection
        line = line[1:].strip()
        try:
            fp, mcline = split_first_token(line)
            fp = os.path.expanduser(expand(fp))
            with open(fp, "w") as file:
                (new_contact, new_scope, last_ack) = await process_redirected_line(mc, mcline, contact, scope, prev_contact, prev_scope, json_output=json_output, sink=file)
        except ValueError:
            logger.error("Couldn't parse filename")
        except OSError as e:
            logger.error(f"Cannot write to file: {e}")

    elif line.startswith("|") : # to process redirection
        line = line[1:].strip()
        try:
            pcom, mcline = split_first_token(line)
            with subprocess.Popen(program_args(pcom), stdin=subprocess.PIPE, stdout=sink if stream else subprocess.PIPE, text=True) as process:
                (new_contact, new_scope, last_ack) = await process_redirected_line(mc, mcline, contact, scope, prev_contact, prev_scope, json_output=json_output, sink=process.stdin)
                if not stream:
                    process.stdin.close()
                    sink.write(process.stdout.read())
        except ValueError:
            logger.error("Couldn't parse name")
        except FileNotFoundError:
            logger.error(f"File not found {pcom}")
        except PermissionError:
            logger.error(f"Permission denied: {pcom}")
        except OSError as e:
            logger.error(f"Cannot pipe: {e}")
        except BrokenPipeError:
            logger.error(f"Broken pipe")

    elif line.startswith("<") : # from process redirection
        try:
            if line[1] == "|":
                key = ""
                line = line[2:].strip()
            else:
                key = line[1:].split("|", 1)[0]
                line = line[1:].split("|", 1)[1].strip()

            # <names;separator| : both parts are optional
            key, _, sep = key.partition(";")
            key, sep = key.strip(), sep or None

            pcom, mcline = split_first_token(line)
            res = subprocess.run(program_args(pcom), capture_output=True, text=True)
            replacement = res.stdout
            if key == "":
                mcline = formatter.format(mcline, *split_output(mcline, replacement, sep))
            else:
                names = [n.strip() for n in key.split(",")]
                if len(names) > 1: # <p,q| : one field of the output per name
                    keywords = dict(zip(names, split_fields(replacement, len(names), sep)))
                else:
                    keywords = {key: protect(replacement.strip())}
                mcline = formatter.format(mcline, **keywords)
            (new_contact, new_scope, last_ack) = await process_redirected_line(mc, mcline, contact, scope, prev_contact, prev_scope, json_output=json_output, sink=sink)
        except IndexError as e:
            logger.error(f"Error with substitution: {e}")
        except ValueError:
            logger.error("Couldn't parse name")
        except FileNotFoundError:
            logger.error(f"File not found {pcom}")
        except PermissionError:
            logger.error(f"Permission denied: {pcom}")
        except OSError as e:
            logger.error(f"Cannot pipe: {e}")
        except BrokenPipeError:
            logger.error(f"Broken pipe")
    else :
        (new_contact, new_scope, last_ack) = await process_pipeline(mc, line, contact, scope, prev_contact, prev_scope, json_output=json_output, sink=sink)
    return new_contact, new_scope, last_ack

async def process_pipeline(mc, pipeline, contact=None, scope="*", prev_contact=None, prev_scope="*", json_output=False, sink=sys.stdout, end="\n"):

    lines = split_pipeline(pipeline)

    last_ack = True
    for line in lines:
        new_contact, new_scope, new_last_ack = await process_line(mc, line, contact=contact, scope=scope,
                                            prev_contact=prev_contact, prev_scope=prev_scope, json_output=json_output, sink=sink, end=end)

        if new_contact != contact :
            prev_contact = contact
            contact = new_contact

        if new_scope != scope :
            prev_scope = scope
            scope = new_scope

        last_ack = new_last_ack and last_ack

    return contact, scope, last_ack

async def process_line(mc, line, contact=None, scope="*", prev_contact=None, prev_scope="*", json_output=False, sink=sys.stdout, end="\n"):
    last_ack = True
    # raw meshcli command as on command line
    if line.startswith("$$") :
        try :
            args = shlex.split(line[2:], posix=True)
            res = await process_cmds(mc, args, json_output=json_output, sink=sink)
            if not res:
                logger.error(f"Problem while executing {args}")
        except ValueError:
            logger.error(f"Error parsing line {line[1:]}")

        return contact, scope, True

    line = line.rstrip("\r\n")

    if line in ["~", "/"]:
        line = "/to ~"

    if line.startswith("/scope") or\
            line.startswith("scope") and contact is None:
        if not scope is None:
            prev_scope = scope
            try:
                newscope = line.split(" ", 1)[1]
                scope = await set_scope(mc, newscope)
            except IndexError:
                sink.write(scope)
                sink.write("\n")

    elif contact is None and (line.startswith("apply_to ") or line.startswith("at ")) or\
         line.startswith("/apply_to ") or line.startswith("/at ") :
        try:
            await apply_command_to_contacts(mc, line.split(" ",2)[1], line.split(" ",2)[2], json_output=json_output, sink=sink, end=end)
        except IndexError:
            logger.error(f"Error with apply_to command parameters")

    elif line.startswith("to ") or line.startswith("/to "): # dest
        dest = line.split(" ", 1)[1]
        if dest.startswith("\"") or dest.startswith("\'") : # if name starts with a quote
            dest = shlex.split(dest, posix=True)[0] # use shlex.split to get contact name between quotes
        dest_scope = None
        if '%' in dest and scope!=None :
            dest_scope = dest.split("%")[-1]
            dest = dest[:-len(dest_scope)-1]
        elif expand(dest) in SCOPES.keys():
            dest_scope = SCOPES[expand(dest)]
        dest = expand(dest)
        nc = await get_contact_from_arg(mc, dest)
        if nc is None:
            if is_ambiguous(mc, dest): # keep the current recipient
                nc = contact
            elif dest == "public" :
                nc = {"adv_name" : "public", "type" : 0, "chan_nb" : 0}
                if hasattr(mc, "channels"):
                    nc["adv_name"] = mc.channels[0]["channel_name"]
            elif dest.startswith("ch"):
                dest = int(dest[2:])
                nc = {"adv_name" : "chan" + str(dest), "type" : 0, "chan_nb" : dest}
                if hasattr(mc, "channels"):
                    nc["adv_name"] = mc.channels[dest]["channel_name"]
            elif dest == ".." : # previous recipient
                nc = prev_contact
                if dest_scope is None and not prev_scope is None:
                    dest_scope = prev_scope
            elif dest == "~" or dest == "/" or dest == mc.self_info['name']:
                nc = None
            elif dest == "!" :
                nc = process_event_message.last_node
            else :
                chan = await get_channel_by_name(mc, dest)
                if chan is None :
                    sink.write(f"Contact '{dest}' not found in contacts.\n")
                    nc = contact
                else:
                    nc = {"adv_name": chan["channel_name"],
                          "type": 0,
                          "chan_nb": chan["channel_idx"],}
        if not contact is None and dest_scope is None \
                and contact["adv_name"] in SCOPES and scope == SCOPES[contact["adv_name"]]:
            # if the scope was associated with that channel
            # then reset scope to default
            dest_scope = ""
        if dest_scope is None: # still None ... keep it as it was
            dest_scope = scope
        if not scope is None and dest_scope != scope: # has scope changed
            prev_scope = scope
            if not dest_scope is None:
                scope = await set_scope(mc, dest_scope)
        if nc != contact :
            last_ack = True
            prev_contact = contact
            contact = nc

    elif line == "to" or line == "/to" :
        if contact is None :
            sink.write(mc.self_info['name'])
        else:
            sink.write(contact["adv_name"])
        sink.write("\n")

    elif line.startswith("/") :
        last_ack = await process_slash_cmd(mc, line, scope, json_output=json_output, sink=sink, end=end)

    # commands that take one parameter (don't need quotes)
    # in a chat this is message text, use /public there
    elif contact is None and line.startswith("public ") :
        cmds = line.split(" ", 1)
        args = [cmds[0], cmds[1]]
        await process_cmds(mc, args, json_output=json_output, sink=sink)

    # lines starting with ! are sent as reply to last received msg
    elif line.startswith("!"):
        ln = process_event_message.last_node
        if ln is None :
            sink.write("No received msg yet !\n")
        elif ln["type"] == 0 :
            await send_chan_msg(mc, ln["chan_nb"], line[1:])
        else :
            last_ack = await msg_ack(mc, ln, line[1:])
            if last_ack == False :
                contact = ln

    # commands are passed through if at root
    elif contact is None or line.startswith(".") :
        try:
            if line.startswith(":"):
                args = ["cli", line[1:].strip()]
                res = await process_cmds(mc, args, json_output=json_output, sink=sink,end=end)
            else:
                args = shlex.split(line, posix=True)
                res = await process_cmds(mc, args, json_output=json_output, sink=sink,end=end)
                if not res and HAS_CLI_CMD: # if command was not found, try cli
                    args = ["cli", line.strip()]
                    res = await process_cmds(mc, args, json_output=json_output, sink=sink,end=end)
            if not res :
                logger.error(f"Problem while running {args}")
        except ValueError:
            logger.error(f"Error processing {line}")

    else:
        if await process_contact_chat_line(mc, contact, line, json_output=json_output,sink=sink,end=end):
            pass

        elif line == "list" : # list command from chat displays contacts on a line
            it = iter(mc.contacts.items())
            first = True
            for c in it :
                if not first:
                    sink.write(", ")
                first = False
                sink.write(f"{c[1]['adv_name']}")
            sink.write("\n")

        elif line.startswith("send") or line.startswith("\"") :
            if line.startswith("send") :
                line = line[5:].strip()
            line = strip_outer_quotes(line)
            if contact["type"] == 0 : # channel, send msg to channel
                await send_chan_msg(mc, contact["chan_nb"], strip_outer_quotes(line))
            else:
                last_ack = await msg_ack(mc, contact, line)

        elif contact["type"] == 0 : # channel, send msg to channel
            await send_chan_msg(mc, contact["chan_nb"], strip_outer_quotes(line))

        elif contact["type"] == 1 : # chat, send to recipient and wait ack
            last_ack = await msg_ack(mc, contact, strip_outer_quotes(line))

        elif contact["type"] == 2 or\
             contact["type"] == 3 or\
             contact["type"] == 4 : # repeater, room, sensor send cmd
            await process_cmds(mc, ["cmd", contact["public_key"], line], json_output=json_output, sink=sink, end=end)

    sink.flush()
    return (contact, scope, last_ack)

async def process_slash_cmd(mc, line, scope, json_output=False, sink=sys.stdout, end="\n"):
    path = line.split(" ", 1)[0]
    if path.count("/") == 1:
        args = line[1:].split(" ")
        dest = args[0]
        dest_scope = None
        if "%" in dest :
            dest_scope = dest.split("%")[-1]
            dest = dest[:-len(dest_scope)-1]
            await set_scope (mc, dest_scope)
        tct = await get_contact_from_arg(mc, dest)
        if len(args)>1 and not tct is None: # a contact, send a message
            if tct["type"] == 1 or tct["type"] == 3: # client or room
                last_ack = await msg_ack(mc, tct, line.split(" ", 1)[1])
            else:
                sink.write("Can only send msg to chan, client or room\n")
        elif tct is not None or not is_ambiguous(mc, dest):
            ch = await get_channel_by_name(mc, dest)
            if len(args)>1 and not ch is None: # a channel, send message
                await send_chan_msg(mc, ch["channel_idx"], line.split(" ", 1)[1])
            elif len(args)>1 and dest == "public": # takes the whole line, as at root
                await process_cmds(mc, ["public", line.split(" ", 1)[1]], json_output=json_output, sink=sink)
            else :
                try :
                    await process_cmds(mc, shlex.split(line[1:], posix=True), json_output=json_output, sink=sink)
                except ValueError:
                    logger.error(f"Error processing line{line[1:]}")
    else:
        cmdline = line[1:].split("/",1)[1]
        contact_name = path[1:].split("/",1)[0]
        dest_scope = None
        if "%" in contact_name:
            dest_scope = contact_name.split("%")[-1]
            contact_name = contact_name[:-len(dest_scope)-1]
            await set_scope (mc, dest_scope)
        tct = await get_contact_from_arg(mc, contact_name)
        if tct is None:
            sink.write(f"{contact_name} is not a contact\n")
        else:
            if await process_contact_chat_line(mc, tct, cmdline, json_output=json_output, sink=sink):
                pass
            else:
                if cmdline != "":
                    if tct["type"] == 1:
                        ret = await msg_ack(mc, tct, cmdline)
                        await set_scope(mc, scope)
                        return ret
                    else :
                        await process_cmds(mc, ["cmd", tct["public_key"], cmdline], json_output=json_output, sink=sink)
                        await set_scope(mc, scope)
                        return True
    await set_scope(mc, scope)
    return True

async def process_contact_chat_line(mc, contact, line, inside=False, json_output=False, sink=sys.stdout, end="\n"):
    # tries several command path for a contact
    # if a path is successfull, return True
    if contact is None or contact["type"] == 0:
        return False

    async def process_second(first_str):
        nonlocal out_str
        res = first_str
        if " " in line:
            secline = line.split(" ", 1)[1]
            with io.StringIO() as strm:
                await process_contact_chat_line(mc, contact, secline, inside=True, json_output=json_output, sink=strm, end=end)
                sec_str = strm.getvalue()
            if sec_str != "" :
                if json_output:
                    res = res + ", " + sec_str
                    if not inside and first_str != "" :
                        res = "[" + res + "]\n"
                elif first_str != "" :
                    res = res + " " + sec_str
                else:
                    res = sec_str

        elif res != "" and (not (json_output and inside)):
            res += end

        sink.write(res)
        sink.flush()

    def make_value(key, value):
        if json_output:
            return json.dumps({key: value})
        else:
            return value

    # if one element in line (most cases) strip the scope and apply it
    if not " " in line and "%" in line:
        dest_scope = line.split("%")[-1]
        line = line[:-len(dest_scope)-1]
        await set_scope (mc, dest_scope)

    if line.startswith(":") : # : will send a command to current recipient
        args=["cmd", contact['public_key'], line[1:]]
        await process_cmds(mc, args, json_output=json_output, sink=sink)
        return True

    if line == "reset path" : # reset path for compat with terminal chat
        args = ["reset_path", contact['public_key']]
        await process_cmds(mc, args, json_output=json_output, sink=sink)
        return True

    if line.startswith("contact_key") or line.startswith("ck"):
        if line.startswith("contact_key:") or line.startswith("ck:"):
            klen = int(line.split(" ")[0].split(":")[1])
            key = contact['public_key'][0:2*klen]
        else:
            key = contact['public_key']
        await process_second(make_value("public_key", key))
        return True

    if line.startswith("contact_type") or line.startswith("ct"):
        await process_second(make_value("contact_type", f"{CONTACT_TYPENAMES[contact['type']]:4}"))
        return True

    if line.startswith("contact_name") or line.startswith("cn"):
        await process_second(make_value("adv_name", contact['adv_name']))
        return True

    if line.startswith("contact_lastmod"):
        out_str = ""
        timestamp = contact["lastmod"]
        if json_output:
            out_str = make_value("lastmod", timestamp)
        else:
            out_str = f"{contact['adv_name']} updated"\
              + f" {datetime.datetime.fromtimestamp(timestamp).strftime('%Y-%m-%d at %H:%M:%S')}"\
              + f" ({timestamp})"
        await process_second(out_str)
        return True

    if line.startswith("path") :
        if contact['out_path_len'] == -1:
            out_str = "Flood"
        elif contact['out_path_len'] == 0:
            out_str = "0 hop"
        else:
            plen = contact['out_path_len']
            phs = contact['out_path_hash_mode']+1
            path_str_in = contact['out_path']
            path_str = path_str_in[:2*phs]
            for i in range(1,plen):
                path_str = path_str + "," + path_str_in[i*phs*2:(i+1)*2*phs]
            out_str = f"{path_str}"
        await process_second(make_value("path", out_str))
        return True

    if line.startswith("sleep ") or line.startswith("s "):
        try:
            sleeptime = parse_duration(line.split(" ",2)[1])
            cmd_pos = 2
        except IndexError: # nothing arg after sleep
            sleeptime = 1
            cmd_pos = 0
        except ValueError:
            sleeptime = 1
            cmd_pos = 1

        try:
            if cmd_pos > 0:
                secline = line.split(" ",cmd_pos)[cmd_pos]
                await process_contact_chat_line(mc, contact, secline, inside=inside, json_output=json_output, sink=sink, end=end)
                sink.flush()
        except IndexError:
            pass

        # will sleep after executed command if there is a command
        await asyncio.sleep(sleeptime)
        return True

    # commands that take contact as second arg will be sent to recipient
    # and can be chained ...
    if line == "sc" or line.startswith("sc ") or line.startswith("share_contact") or\
            line == "ec" or line.startswith("ec ") or line.startswith("export_contact") or\
            line == "uc" or line.startswith("uc ") or line.startswith("upload_contact") or\
            line == "rp" or line.startswith("rp ") or line.startswith("reset_path") or\
            line == "dp" or line.startswith("dp ") or line.startswith("disc_path") or\
            line.startswith("contact_info") or line == "ci" or line.startswith("ci ") or\
            line.startswith("req_status") or line == "rs" or line.startswith("rs ") or\
            line.startswith("req_neighbours") or line == "rn" or line.startswith("rn ") or\
            line.startswith("req_telemetry") or line == "rt" or line.startswith("rt ") or\
            line.startswith("req_regions") or line == "rr" or line.startswith("rr ") or\
            line.startswith("req_owner") or line == "ro" or line.startswith("ro ") or\
            line == "roi" or line.startswith("roi ") or\
            line.startswith("req_clock") or\
            line.startswith("req_acl") or line == "ra" or line.startswith("ra ") or\
            line.startswith("path ") or line == "path" or\
            line.startswith("advert_path") or line == "ap" or line.startswith("ap ") or\
            line.startswith("reset_advert_time") or\
            line.startswith("unsub_telemetry") or\
            line.startswith("logout") :
        args = [line.split()[0], contact['public_key']]
        out_str = ""
        with io.StringIO() as strm:
            await process_cmds(mc, args, json_output=json_output, sink=strm, end="")
            out_str = strm.getvalue()
        await process_second(out_str)
        return True

    # special case for rp that can be chained from cmdline
    if line.startswith("rp ") or line.startswith("reset_path ") :
        args = ["rp", contact['public_key']]
        await process_cmds(mc, args, json_output=json_output, sink=sink)
        secline = line.split(" ", 1)[1]
        await process_contact_chat_line(mc, contact, secline, inside=inside, json_output=json_output, sink=sink, end=end)
        return True

    if line.startswith("set timeout "):
        cmds=line.split(" ")
        contact["timeout"] = parse_duration(cmds[2])
        return True

    if line == "get timeout":
        timeout_str = f"timeout: {0 if not 'timeout' in contact else contact['timeout']}"
        if json_output:
            sink.write(json.dumps({"timeout": timeout_str}))
        else:
            sink.write(timeout_str + "\n")
        sink.flush()
        return True

    if contact["type"] == 4 and\
            (line.startswith("get mma ")) or\
         contact["type"] > 1 and\
            (line.startswith("get telemetry") or line.startswith("get status") or line.startswith("get acl")):
        cmds = line.split(" ")
        args = [f"req_{cmds[1]}", contact['public_key']]
        if len(cmds) > 2 :
            args = args + cmds[2:]
        if line.startswith("get mma ") and len(args) < 4:
            args.append("0")
        await process_cmds(mc, args, json_output=json_output, sink=sink)
        return True

    # special treatment for setperm to support contact name as param
    if contact["type"] > 1 and\
        (line.startswith("setperm ") or line.startswith("set perm ")):
        try:
            cmds = shlex.split(line, posix=True)
            off = 1 if line.startswith("set perm") else 0
            name = cmds[1 + off]
            perm_string = cmds[2 + off]
            if (perm_string.startswith("0x")):
                perm = int(perm_string,0)
            elif (perm_string.startswith("#")):
                perm = int(perm_string[1:])
            else:
                perm = int(perm_string,16)
            ct= await get_contact_from_arg(mc, name)
            if ct is None:
                if is_ambiguous(mc, name):
                    return True
                if name == "self" or mc.self_info["public_key"].startswith(name):
                    key = mc.self_info["public_key"]
                else:
                    key = name
            else:
                key=ct["public_key"]
            newline=f"setperm {key} {perm}"
            await process_cmds(mc, ["cmd", contact["public_key"], newline], json_output=json_output, sink=sink)
        except IndexError:
            sink.write("Wrong number of parameters")
            sink.flush()
        return True

    # trace called on a contact
    if line == "trace" or line == "tr" :
        out_str = ""
        with io.StringIO() as strm:
            await print_trace_to(mc, contact, json_output=json_output, sink=strm, end="")
            await process_second(strm.getvalue())
        return True

    if line == "dtrace" or line == "dt" :
        out_str = ""
        with io.StringIO() as strm:
            await print_disc_trace_to(mc, contact, json_output=json_output, sink=strm, end="")
            await process_second(strm.getvalue())
        return True

    # same but for commands with a parameter
    if " " in line:
        cmds = line.split(" ", 1)

        if cmds[0] == "timer": # timer on this contact (a user-given -c still overrides)
            args = shlex.split(line, posix=True)
            await process_cmds(mc, args[:1] + ["-c" + contact["public_key"]] + args[1:], json_output=json_output, sink=sink)
            return True

        if "%" in cmds[0]:
            dest_scope = cmds[0].split("%")[-1]
            cmds[0] = cmds[0][:-len(dest_scope)-1]
            await set_scope(mc, dest_scope)

        if cmds[0] == "cmd" or cmds[0] == "msg" or\
                cmds[0] == "cp" or cmds[0] == "change_path" or\
                cmds[0] == "cf" or cmds[0] == "change_flags" or\
                cmds[0] == "req_binary" or\
                cmds[0] == "login" :
            text = cmds[1]
            if cmds[0] == "msg":
                text = strip_outer_quotes(text)
            args = [cmds[0], contact['public_key'], text]
            await process_cmds(mc, args, json_output=json_output, sink=sink)
            return True

        cmds = line.split(" ")
        if cmds[0] == "sub_telemetry":
            args = [cmds[0], contact['public_key'], cmds[1], cmds[2]]
            await process_cmds(mc, args, json_output=json_output, sink=sink)
            return True

    if line == "login": # use stored password or prompt for it
        password_file = ""
        password = ""
        if os.path.isdir(MCCLI_CONFIG_DIR) :
            # this is the new correct password file, using pubkey
            password_file = MCCLI_CONFIG_DIR + contact["public_key"] + ".pass"
            if os.path.exists(password_file) :
                try:
                    os.chmod(password_file, 0o600) # it may have been left readable by others
                except OSError:
                    pass
                with open(password_file, "r", encoding="utf-8") as f :
                    password=f.readline().strip()

        typed = password == ""
        if typed:
            try:
                sink.flush()
                sess = PromptSession(f"Password for {contact['adv_name']}: ", is_password=True)
                password = await sess.prompt_async()
            except EOFError:
                logger.info("Canceled")
                return True

        logged_in = []
        subscription = mc.subscribe(EventType.LOGIN_SUCCESS, logged_in.append)
        try:
            args = ["login", contact['public_key'], password]
            await process_cmds(mc, args, json_output=json_output, sink=sink)
        finally:
            subscription.unsubscribe()

        if typed and logged_in and password_file != "": # only keep a password that works
            private = lambda path, flags: os.open(path, flags, 0o600)
            with open(password_file, "w", encoding="utf-8", opener=private) as f :
                f.write(password)
        return True

    if line.startswith("forget_password") or line.startswith("fp"):
        password_file = MCCLI_CONFIG_DIR + contact['public_key'] + ".pass"
        if os.path.exists(password_file):
            os.remove(password_file)
        try:
            secline = line.split(" ", 1)[1]
            await process_contact_chat_line(mc, contact, secline, inside=inside, json_output=json_output, sink=sink, end=end)
        except IndexError:
            pass
        return True

    if contact["type"] == 4 and \
        (line.startswith("req_mma ") or line.startswith('rm ')) :
        cmds = line.split(" ")
        if len(cmds) < 3 :
            cmds.append("0")
        args = [cmds[0], contact['public_key'], cmds[1], cmds[2]]
        await process_cmds(mc, args, json_output=json_output, sink=sink)
        return True

    return False

async def apply_command_to_contacts(mc, contact_filter, line, json_output=False, sink=sys.stdout, end="\n"):
    upd_before = None
    upd_after = None
    adv_before = None
    adv_after = None
    contact_type = None
    min_hops = None
    max_hops = None
    flags = None
    count = 0

    await mc.ensure_contacts()

    filters = expand(contact_filter).split(",")
    for f in filters:
        if f == "all":
            pass
        elif f[0] == "u": #updated
            val_str = f[2:]
            t = time.time()
            if val_str[-1] in "smhd": # age
                t = t - parse_duration(val_str)
            else:
                t = int(val_str)
            if f[1] == "<": #before
                upd_before = t
            elif f[1] == ">":
                upd_after = t
            else:
                logger.error(f"Time filter can only be < or >")
                return ""
        elif f[0] == "a": # last advert
            val_str = f[2:]
            t = time.time()
            if val_str[-1] in "smhd": # age
                t = t - parse_duration(val_str)
            else:
                t = int(val_str)
            if f[1] == "<": #before
                adv_before = t
            elif f[1] == ">":
                adv_after = t
            else:
                logger.error(f"Time filter can only be < or >")
                return ""
        elif f[0] == "t": # type
            if f[1] == "=":
                contact_type = int(f[2:])
            else:
                logger.error(f"Type can only be equals to a value")
                return ""
        elif f[0] == "d": # direct
            min_hops=0
        elif f[0] == "f": # flood
            max_hops=-1
        elif f[0] == "h": # hop number
            if f[1] == ">":
                min_hops = int(f[2:])+1
            elif f[1] == "<":
                max_hops = int(f[2:])-1
            elif f[1] == "=":
                min_hops = int(f[2:])
                max_hops = int(f[2:])
        elif f[0] == "b": # flag bits
            if f[1] == "=":
                flags = int(f[2:])
        else:
            logger.error(f"Unknown filter {f}")
            return ""

    if json_output:
        sink.write("[\n")
    out_str=""
    has_prev=False
    for c in dict(mc._contacts).items():
        contact = c[1]
        if (contact_type is None or contact["type"] == contact_type) and\
                (upd_before is None or contact["lastmod"] < upd_before) and\
                (upd_after is None or contact["lastmod"] > upd_after) and\
                (adv_before is None or contact["last_advert"] < adv_before) and\
                (adv_after is None or contact["last_advert"] > adv_after) and\
                (min_hops is None or contact["out_path_len"] >= min_hops) and\
                (max_hops is None or contact["out_path_len"] <= max_hops) and\
                (flags is None or contact["flags"] & flags == flags):

            count = count + 1

            with io.StringIO() as strm:

                if await process_contact_chat_line(mc, contact, line, json_output=json_output, sink=strm, end=""):
                    pass

                elif line == "remove_contact":
                    args = [line, contact['public_key']]
                    await process_cmds(mc, args, json_output=json_output, sink=strm, end="")

                elif line.startswith("send") or line.startswith("\"") :
                    if line.startswith("send") :
                        line = line[5:].strip()
                    await msg_ack(mc, contact, strip_outer_quotes(line))

                elif contact["type"] == 2 or\
                     contact["type"] == 3 or\
                     contact["type"] == 4 : # repeater, room, sensor send cmd
                    await process_cmds(mc, ["cmd", contact["public_key"], line], json_output=json_output, sink=strm, end="")
                    # wait for a reply from cmd
                    await mc.wait_for_event(EventType.MESSAGES_WAITING, timeout=7)

                else:
                    logger.error(f"Can't send {line} to {contact['adv_name']}")
                out_str = strm.getvalue()
                if out_str != "" :
                    if has_prev:
                        if json_output:
                            sink.write(",")
                        sink.write("\n")
                    else:
                        has_prev = True
                sink.write(out_str)
    if json_output:
        sink.write("\n]"+end)
    else:
        sink.write(f"> {count} matches in contacts{end}")
    sink.flush()
    return

async def send_cmd (mc, contact, cmd) :
    cmd = expand(cmd)
    res = await mc.commands.send_cmd(contact, cmd)
    if not res is None and not res.type == EventType.ERROR:
        res.payload["expected_ack"] = res.payload["expected_ack"].hex()
        if isinstance(contact, dict):
            sent = res.payload.copy()
            sent["type"] = "SENT_CMD"
            sent["recipient"] = contact["adv_name"]
            sent["text"] = cmd
            sent["txt_type"] = 1
            sent["sender"] = mc.self_info['name']
            sent["name"] = sent["recipient"]
            await log_message(mc, sent)
    return res

async def send_chan_msg(mc, nb, msg):
    msg = expand(msg)
    res = await mc.commands.send_chan_msg(nb, msg)
    if not res is None and not res.type == EventType.ERROR:
        sent = res.payload.copy()
        sent["type"] = "SENT_CHAN"
        sent["channel_idx"] = nb
        if hasattr(mc, "channels"):
            chan_name = mc.channels[nb]["channel_name"]
        else:
            chan_name = f"channel {nb}"
        sent["chan_name"] = chan_name
        sent["recipient"] = chan_name
        sent["text"] = msg
        sent["txt_type"] = 0
        sent["sender"] = mc.self_info['name']
        sent["name"] = chan_name
        await log_message(mc, sent)
    return res

async def send_msg (mc, contact, msg) :
    msg = expand(msg)
    res = await mc.commands.send_msg(contact, msg)
    if not res is None and not res.type == EventType.ERROR:
        res.payload["expected_ack"] = res.payload["expected_ack"].hex()
        if isinstance(contact, dict):
            sent = res.payload.copy()
            sent["type"] = "SENT_MSG"
            sent["recipient"] = contact["adv_name"]
            sent["text"] = msg
            sent["txt_type"] = 0
            sent["sender"] = mc.self_info['name']
            sent["name"] = sent["recipient"]
            await log_message(mc, sent)
    return res

async def msg_ack (mc, contact, msg) :
    msg = expand(msg)
    timeout = 0 if not isinstance(contact, dict) or not 'timeout' in contact\
        else contact['timeout']
    res = await mc.commands.send_msg_with_retry(contact, msg,
                max_attempts=msg_ack.max_attempts,
                flood_after=msg_ack.flood_after,
                max_flood_attempts=msg_ack.max_flood_attempts,
                timeout=timeout)
    if not res is None and not res.type == EventType.ERROR:
        res.payload["expected_ack"] = res.payload["expected_ack"].hex()
        if isinstance(contact, dict):
            sent = res.payload.copy()
            sent["type"] = "SENT_MSG"
            sent["recipient"] = contact["adv_name"]
            sent["text"] = msg
            sent["txt_type"] = 0
            sent["sender"] = mc.self_info['name']
            sent["name"] = sent["recipient"]
            await log_message(mc, sent)
    return not res is None
msg_ack.max_attempts=3
msg_ack.flood_after=2
msg_ack.max_flood_attempts=1

async def set_scope (mc, scope) :
    if scope is not None:
        scope = expand(scope)
    if not set_scope.has_scope:
        return None

    if scope == "None" or scope == "0" or scope == "clear" or scope == "" :
        scope = ""

    if set_scope.current_scope == scope:
        return scope

    res = await mc.commands.set_flood_scope(scope)
    if res is None :
        return None

    if res.type == EventType.ERROR:
        if "error_code" in res.payload and res.payload["error_code"] == 1: #unsupported
            set_scope.has_scope = False
        return None

    set_scope.current_scope = scope

    return scope
set_scope.has_scope = True
set_scope.current_scope = None

async def get_channel (mc, chan) :
    if not chan.isnumeric():
        return await get_channel_by_name(mc, chan)

    nb = int(chan)
    if hasattr(mc, 'channels') and nb < len(mc.channels) :
        return mc.channels[nb]

    res = await mc.commands.get_channel(nb)
    if res.type == EventType.ERROR:
        return None

    info = res.payload
    info["channel_secret"] = info["channel_secret"].hex()
    return info

async def set_channel (mc, chan, name, key=None):

    if isinstance(chan, str):
        if chan.isnumeric():
            nb = int(chan)
        else:
            c = await get_channel_by_name(mc, chan)
            if c is None:
                return None
            nb = c['channel_idx']
    elif isinstance(chan, int):
        nb = chan
    else:
        return None

    res = await mc.commands.set_channel(nb, name, key)

    if res.type == EventType.ERROR:
        return None

    res = await mc.commands.get_channel(nb)
    if res.type == EventType.ERROR:
        return None

    info = res.payload
    info["channel_secret"] = info["channel_secret"].hex()

    if hasattr(mc,'channels') :
        mc.channels[nb] = info

    return info

async def get_channel_by_name (mc, name):
    name = expand(name)
    if not hasattr(mc, 'channels') :
        await get_channels(mc)

    for c in mc.channels:
        if c['channel_name'] == name:
            return c

    return None

async def get_contacts(mc, anim=False, lastomod=0, timeout=5):
    if mc._contacts:
        return

    if anim:
        print("Fetching contacts ", end="", flush=True)

    loop = asyncio.get_running_loop()
    result = loop.create_future()
    state = {"n": 0, "activity": False}

    def on_next(event):
        state["n"] += 1
        state["activity"] = True
        if anim:
            print(".", end="", flush=True)

    def on_end(event):
        logger.debug(f"get_contacts: got {event.type}")
        if not result.done():
            result.set_result(event)

    subs = [
        mc.subscribe(EventType.NEXT_CONTACT, on_next),
        mc.subscribe(EventType.CONTACTS, on_end),
        mc.subscribe(EventType.ERROR, on_end),
    ]

    try:
        await mc.commands.get_contacts_async()

        while True:
            state["activity"] = False
            try:
                # shield so the timeout doesn't cancel the future itself
                event = await asyncio.wait_for(asyncio.shield(result), timeout)
            except asyncio.TimeoutError:
                if state["activity"]:
                    continue            # still receiving contacts, keep waiting
                logger.debug("Timeout while getting contacts")
                return None

            if anim:
                if event.type == EventType.CONTACTS:
                    print(max(len(event.payload) - state["n"], 0) * "." + " Done")
                else:
                    print(" Error")
            return event
    finally:
        for s in subs:
            s.unsubscribe()

async def get_channels (mc, anim=False) :
    if hasattr(mc, 'channels') :
        return mc.channels

    if anim:
        print("Fetching channels ", end="", flush=True)

    ch = 0
    mc.channels = []
    failures = 0
    while True:
        res = await mc.commands.get_channel(ch)
        if res.type == EventType.ERROR or res.payload.get("channel_idx") != ch:
            # "not found" (or unsupported) is the end of the list, anything else
            # is a stray error or reply meant for another command: ask again
            if res.type == EventType.ERROR and res.payload.get("error_code") in (1, 2):
                break
            failures += 1
            # no answer at all means the link is gone, don't retry that
            if failures > 5 or res.payload.get("reason") == "no_event_received":
                logger.warning(f"Channel list is incomplete, stopped at {ch}")
                break
            await asyncio.sleep(0.2)
            continue
        failures = 0
        info = res.payload
        info["channel_secret"] = info["channel_secret"].hex()
        mc.channels.append(info)
        ch = ch + 1
        if anim:
            print(".", end="", flush=True)
    if anim:
        print (" Done")
    return mc.channels

async def print_trace_to (mc, contact, json_output=False, sink=sys.stdout, end="\n"):
    path = contact["out_path"]
    path_len = contact["out_path_len"]
    path_hash_len = await mc.commands.get_path_hash_mode() + 1
    trace = ""

    if path_len == -1:
        if json_output:
            sink.write(json.dumps({"error": "No path to destination"}) + end)
        else:
            sink.write("No path to destination" + end)
        sink.flush()
        return

    if path_hash_len == 3:
        # will request a path with hash_len = 2
        path_hash_len = 2
        new_path = ""
        for i in range(0, path_len):
            new_path = new_path + path[6*(path_len-i-1):6*(path_len-i-1)+4]
        path = new_path

    if contact["type"] == 2 or contact["type"] == 3:
        # repeater or room, can trace to the contact itself
        trace = contact["public_key"][0:2*path_hash_len]

    for i in range(0, path_len):
        elem = path[2*path_hash_len*(path_len-i-1):2*path_hash_len*(path_len-i)]
        trace = elem if trace=="" else f"{elem}{trace}{elem}"

    if path_hash_len >= 2:
        trace = trace + ":1"

    await process_cmds(mc, ["trace", trace], json_output=json_output, sink=sink, end=end)

async def discover_path(mc, contact):
    await mc.ensure_contacts()
    timeout = 0 if not "timeout" in contact else contact["timeout"]
    res = await mc.commands.send_path_discovery_sync(contact, timeout)
    if res is None:
        return {"error": "timeout"}
    else :
        return res.payload

async def print_disc_trace_to (mc, contact, json_output=False, sink=sys.stdout, end="\n"):
    p = await discover_path(mc, contact)
    if p is None:
        logger.error("Error discovering path")
        return

    if "error" in p:
        logger.error("Timeout discovering path")
        return

    inp = p["in_path"]
    outp = p["out_path"]
    inp_l = int(len(inp)/2)
    outp_l = int(len(outp)/2)

    trace = ""

    for i in range(0, outp_l):
        elem = outp[2*i:2*(i+1)]
        trace = elem if trace == "" else f"{trace},{elem}"

    if contact["type"] == 2 or contact["type"] == 3:
        # repeater or room, can trace to the contact itself
        elem = contact["public_key"][0:2]
        trace = elem if trace == "" else f"{trace},{elem}"

    for i in range(0, inp_l):
        elem = inp[2*i:2*(i+1)]
        if trace == "":
            trace = elem
        elif trace[-2:] != elem:
            trace = f"{trace},{elem}"

    logger.info(f"Trying {trace}")

    await process_cmds(mc, ["trace", trace], json_output=json_output, sink=sink, end=end)


def contact_matches(mc, arg):
    """ contacts arg can designate, more than one means it is ambiguous """
    by_key = None
    try: # try only if its a valid hex
        int(arg ,16)
        by_key = mc.get_contact_by_key_prefix(arg)
    except ValueError:
        pass
    # 12 chars is what lists show, long enough to be taken as a key
    if by_key is not None and len(arg) >= 12:
        return [by_key]

    matches = []
    named = mc.get_contact_by_name(arg)
    if named is not None: # it returns the first one only, look for namesakes
        matches = [named] + [c for c in mc.contacts.values()
                             if c is not named and c.get("adv_name", "").lower() == arg.lower()]
    if by_key is not None:
        if not matches:
            return [by_key]
        # a name that is also someone else's key prefix
        matches += [c for c in mc.contacts.values()
                    if c["public_key"].startswith(arg.lower()) and c not in matches]
    return matches

def is_ambiguous(mc, arg):
    return len(contact_matches(mc, expand(arg))) > 1

async def get_contact_from_arg(mc, arg):
    arg = expand(arg)
    await mc.ensure_contacts()

    matches = contact_matches(mc, arg)
    if len(matches) > 1:
        found = ", ".join(f"{c['adv_name']!r} [{c['public_key'][:12]}]" for c in matches)
        logger.error(f"'{arg}' matches several contacts, use the key instead : {found}")
        return None

    return matches[0] if matches else None

async def next_cmd(mc, raw, json_output=False, sink=sys.stdout, end="\n"):
    """ process next command
        returns (following, output_str)
    """
    global ARROW_HEAD, SLASH_START, SLASH_END, INVERT_SLASH, LAST_HANDLER_ID, LAST_TIMER_ID
    global LC_DISPLAY_TYPES, LC_OUTPUT_FORMAT, LC_SORT_ORDER
    global LAST_DISCOVERED_NODES
    output_str = ""
    try :
        argnum = 0
        cmds = [expand(c) for c in raw]

        if TOKEN_RE.search(raw[0]):
            logger.error(f"An external value cannot be used as a command: {cmds[0]!r}")
            return ([], output_str) # stop here, without falling back to cli

        if cmds[0].startswith("?") : # get some help
            get_help_for(cmds[0][1:], context="line")
            return (raw[argnum+1:], output_str)

        if cmds[0].startswith(".") : # override json_output
            json_output = True
            cmd = cmds[0][1:]
        else:
            cmd = cmds[0]
        match cmd :
            case "help" :
                command_help()

            case "ver" | "query" | "v" | "q":
                res = await mc.commands.send_device_query()
                logger.debug(res)
                if res.type == EventType.ERROR :
                    output_str += f"ERROR: {res}{end}"
                elif json_output :
                    output_str += json.dumps(res.payload, indent=4)+end
                else :
                    output_str += f"Device info :\n"
                    if res.payload["fw ver"] >= 3:
                        output_str += f" Model: {res.payload['model']}\n"
                        output_str += f" Version: {res.payload['ver']}\n"
                        output_str += f" Comp. radio protocol: {res.payload['fw ver']}\n"
                        output_str += f" Build date: {res.payload['fw_build']}\n"
                        if "repeat" in res.payload :
                            output_str += f" Repeat: {'on' if res.payload['repeat'] else 'off'}{end}"
                    else :
                        output_str += f" Firmware version : {res.payload['fw ver']}{end}"

            case "clock" :
                if len(cmds) > 1 and cmds[1] == "sync" :
                    argnum=1
                    res = await mc.commands.set_time(int(time.time()))
                    logger.debug(res)
                    if res.type == EventType.ERROR:
                        if res.payload["error_code"] == 6 :
                            if json_output:
                                output_str += json.dumps({"ok": "No sync needed"})+end
                            else:
                                output_str += f"No time sync needed{end}"
                        elif json_output :
                            output_str += json.dumps({"error" : "Error syncing time"})+end
                        else:
                            output_str += f"Error syncing time: {res}{end}"
                    elif json_output :
                        res.payload["ok"] = "time synced"
                        output_str += json.dumps(res.payload, indent=4)+end
                    else :
                        output_str += f"Time synced{end}"
                else:
                    res = await mc.commands.get_time()
                    if res is None or res.type == EventType.ERROR:
                        output_str += f"Error getting time: {res}{end}"
                    elif json_output :
                        timestamp = res.payload["time"]
                        output_str += json.dumps(res.payload, indent=4)+end
                    else :
                        timestamp = res.payload["time"]
                        output_str += 'Current time :'\
                            + f' {datetime.datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M:%S")}'\
                            + f' ({timestamp})'\
                            + end

            case "sync_time"|"clock sync"|"st": # keep if for the st shortcut
                res = await mc.commands.set_time(int(time.time()))
                logger.debug(res)
                if res.type == EventType.ERROR:
                    if res.payload["error_code"] == 6 :
                        if json_output:
                            output_str += json.dumps({"ok": "No sync needed"})+end
                        else:
                            output_str += f"No time sync needed{end}"
                    elif json_output :
                        output_str += json.dumps({"error" : "Error syncing time"})+end
                    else:
                        output_str += f"Error syncing time: {res}{end}"
                elif json_output :
                    res.payload["ok"] = "time synced"
                    output_str += json.dumps(res.payload, indent=4)+end
                else:
                    output_str += f"Time synced{end}"

            case "time" :
                argnum = 1
                res = await mc.commands.set_time(cmds[1])
                logger.debug(res)
                if res.type == EventType.ERROR:
                    if json_output :
                        output_str += json.dumps({"error" : "Error setting time"})+end
                    else:
                        output_str += f"Error setting time: {res}{end}"
                elif json_output :
                    output_str += json.dumps(res.payload, indent=4)+end
                else:
                    output_str += f"Time set{end}"

            case "apply_to"|"at":
                argnum = 2
                await apply_command_to_contacts(mc, cmds[1], raw[2], json_output=json_output, sink=sink)

            case "set":
                argnum = 2
                match cmds[1]:
                    case "help" :
                        argnum = 1
                        get_help_for("set")
                    case "lc_output_format":
                        LC_OUTPUT_FORMAT=cmds[2]
                    case "lc_sort_order":
                        LC_SORT_ORDER=cmds[2]
                    case "max_flood_attempts":
                        msg_ack.max_flood_attempts=int(cmds[2])
                    case "max_attempts":
                        msg_ack.max_attempts=int(cmds[2])
                    case "flood_after":
                        msg_ack.flood_after=int(cmds[2])
                    case "classic_prompt":
                        interactive_loop.classic = (cmds[2] == "on")
                        if json_output :
                            output_str += json.dumps({"cmd" : cmds[1], "param" : cmds[2]})+end
                    case "arrow_head":
                        ARROW_HEAD = cmds[2]
                    case "slash_start":
                        SLASH_START = cmds[2]
                    case "slash_end":
                        SLASH_END = cmds[2]
                    case "invert_slash":
                        INVERT_SLASH = cmds[2] == "on"
                    case "display_channel_data":
                        process_event_message.display_channel_data = (cmds[2] == "on")
                    case "color" :
                        process_event_message.color = (cmds[2] == "on")
                        if json_output :
                            output_str += json.dumps({"cmd" : cmds[1], "param" : cmds[2]})+end
                    case "print_timestamp" :
                        process_event_message.timestamp = cmds[2]
                        if json_output :
                            output_str += json.dumps({"cmd" : cmds[1], "param" : cmds[2]})+end
                    case "focus" :
                        if cmds[2] == "toggle":
                            process_event_message.focus = not process_event_message.focus
                            if json_output :
                                output_str += json.dumps({"focus" : process_event_message.focus})+end
                            else:
                                output_str += f"focus: {'on' if process_event_message.focus else 'off'}{end}"
                        else:
                            process_event_message.focus = (cmds[2] == "on") or (cmds[2] == "1")
                        if not process_event_message.focus:
                            output_str += await flush_unread(mc, json_output)
                    case "print_scope" :
                        process_event_message.print_scope = (cmds[2] == "on")
                        if json_output :
                            output_str += json.dumps({"cmd" : cmds[1], "param" : cmds[2]})+end
                    case "print_snr" :
                        process_event_message.print_snr = (cmds[2] == "on")
                        if json_output :
                            output_str += json.dumps({"cmd" : cmds[1], "param" : cmds[2]})+end
                    case "json_log_rx" :
                        handle_log_rx.json_log_rx = (cmds[2] == "on")
                        if json_output :
                            output_str += json.dumps({"cmd" : cmds[1], "param" : cmds[2]})+end
                    case "channel_echoes" :
                        handle_log_rx.channel_echoes = (cmds[2] == "on")
                        if json_output :
                            output_str += json.dumps({"cmd" : cmds[1], "param" : cmds[2]})+end
                    case "advert_echoes" :
                        handle_log_rx.advert_echoes = (cmds[2] == "on")
                        if json_output :
                            output_str += json.dumps({"cmd" : cmds[1], "param" : cmds[2]})+end
                    case "echo_unk_chans" :
                        handle_log_rx.echo_unk_chans = (cmds[2] == "on")
                        if json_output :
                            output_str += json.dumps({"cmd" : cmds[1], "param" : cmds[2]})+end
                    case "print_adverts" :
                        handle_advert.print_adverts = (cmds[2] == "on")
                        if json_output :
                            output_str += json.dumps({"cmd" : cmds[1], "param" : cmds[2]})+end
                    case "print_path_updates" :
                        handle_path_update.print_path_updates = (cmds[2] == "on")
                        if json_output :
                            output_str += json.dumps({"cmd" : cmds[1], "param" : cmds[2]})+end
                    case "print_new_contacts" :
                        handle_new_contact.print_new_contacts = (cmds[2] == "on")
                        if json_output :
                            output_str += json.dumps({"cmd" : cmds[1], "param" : cmds[2]})+end
                    case "json_msgs" :
                        handle_message.json_output = (cmds[2] == "on")
                        if json_output :
                            output_str += json.dumps({"cmd" : cmds[1], "param" : cmds[2]})+end
                    case "pin":
                        res = await mc.commands.set_devicepin(cmds[2])
                        logger.debug(res)
                        if res.type == EventType.ERROR:
                            output_str += f"Error: {res}{end}"
                        elif json_output :
                            output_str += json.dumps(res.payload, indent=4)+end
                        else:
                            output_str += f"ok{end}"
                    case "radio":
                        params=cmds[2].split(",")
                        if len (params) > 4:
                            repeat = params[4] == "repeat" or\
                                params[4] == "on" or\
                                params[4] == "1" or\
                                params[4] == "yes"
                            res=await mc.commands.set_radio(params[0], params[1], params[2], params[3], repeat)
                        else:
                            res=await mc.commands.set_radio(params[0], params[1], params[2], params[3])
                        logger.debug(res)
                        if res.type == EventType.ERROR:
                            output_str += f"Error: {res}{end}"
                        elif json_output :
                            output_str += json.dumps(res.payload, indent=4)+end
                        else:
                            output_str += f"ok{end}"
                    case "path_hash_mode"|"path.hash.mode":
                        mode = int(cmds[2])
                        if mode >= 3:
                            logger.error(f"Can't set value to {mode}")
                        else:
                            res = await mc.commands.set_path_hash_mode(mode)
                            if res.type == EventType.ERROR:
                                output_str += f"Error: {res}{end}"
                            elif json_output:
                                output_str += json.dumps(res.payload, indent=4)+end
                            else:
                                output_str += f"ok{end}"
                    case "name":
                        res = await mc.commands.set_name(cmds[2])
                        logger.debug(res)
                        if res.type == EventType.ERROR:
                            output_str += f"Error: {res}{end}"
                        elif json_output :
                            output_str += json.dumps(res.payload, indent=4)+end
                        else:
                            output_str += f"ok{end}"
                    case "tx":
                        res = await mc.commands.set_tx_power(cmds[2])
                        logger.debug(res)
                        if res.type == EventType.ERROR:
                            output_str += f"Error: {res}{end}"
                        elif json_output :
                            output_str += json.dumps(res.payload, indent=4)+end
                        else:
                            output_str += f"ok{end}"
                    case "lat":
                        if "adv_lon" in mc.self_info :
                            lon = mc.self_info['adv_lon']
                        else:
                            lon = 0
                        lat = float(cmds[2])
                        res = await mc.commands.set_coords(lat, lon)
                        logger.debug(res)
                        if res.type != EventType.ERROR:
                            mc.self_info.update(adv_lat=lat, adv_lon=lon)
                        if res.type == EventType.ERROR:
                            output_str += f"Error: {res}{end}"
                        elif json_output :
                            output_str += json.dumps(res.payload, indent=4)+end
                        else:
                            output_str += f"ok{end}"
                    case "lon":
                        if "adv_lat" in mc.self_info :
                            lat = mc.self_info['adv_lat']
                        else:
                            lat = 0
                        lon = float(cmds[2])
                        res = await mc.commands.set_coords(lat, lon)
                        logger.debug(res)
                        if res.type != EventType.ERROR:
                            mc.self_info.update(adv_lat=lat, adv_lon=lon)
                        if res.type == EventType.ERROR:
                            output_str += f"Error: {res}{end}"
                        elif json_output :
                            output_str += json.dumps(res.payload, indent=4)+end
                        else:
                            output_str += f"ok{end}"
                    case "coords":
                        params=cmds[2].split(",")
                        lat, lon = float(params[0]), float(params[1])
                        res = await mc.commands.set_coords(lat, lon)
                        logger.debug(res)
                        if res.type != EventType.ERROR:
                            mc.self_info.update(adv_lat=lat, adv_lon=lon)
                        if res.type == EventType.ERROR:
                            output_str += f"Error: {res}{end}"
                        elif json_output :
                            output_str += json.dumps(res.payload, indent=4)+end
                        else:
                            output_str += f"ok{end}"
                    case "private_key":
                        params=bytes.fromhex(cmds[2])
                        res = await mc.commands.import_private_key(params)
                        logger.debug(res)
                        if res.type == EventType.ERROR:
                            output_str += f"Error: {res}{end}"
                        elif json_output :
                            output_str += json.dumps(res.payload, indent=4)+end
                        else:
                            output_str += f"ok{end}"
                    case "tuning":
                        params=cmds[2].split(",")
                        res = await mc.commands.set_tuning(
                            int(params[0]), int(params[1]))
                        logger.debug(res)
                        if res.type == EventType.ERROR:
                            output_str += f"Error: {res}{end}"
                        elif json_output :
                            output_str += json.dumps(res.payload, indent=4)+end
                        else:
                            output_str += f"ok{end}"
                    case "manual_add_contacts":
                        mac = (cmds[2] == "on") or (cmds[2] == "true") or (cmds[2] == "yes") or (cmds[2] == "1")
                        res = await mc.commands.set_manual_add_contacts(mac)
                        if res.type == EventType.ERROR:
                            output_str += f"Error : {res}{end}"
                        else :
                            output_str += f"manual add contact: {mac}{end}"
                    case "autoadd_config":
                        cmds[2] = cmds[2].lower() # lowercase argument
                        try:
                            flags = int(cmds[2], 0)
                        except ValueError: # not int, find bits from string
                            flags = 0
                            if "ov" in cmds[2]: # overwrite
                                flags = flags|0x01
                            if "cha" in cmds[2] or "cli" in cmds[2]: # chat / client
                                flags = flags|0x02
                            if "rep" in cmds[2] or "rpt" in cmds[2]: # repeater
                                flags = flags|0x04
                            if "roo" in cmds[2]: # room
                                flags = flags|0x08
                            if "sen" in cmds[2]: # sensor
                                flags = flags|0x10

                        res = await mc.commands.set_autoadd_config(flags)
                        if res.type == EventType.ERROR:
                            output_str += f"Error : {res}{end}"
                    case "multi_acks":
                        ma = (cmds[2] == "on") or (cmds[2] == "true") or (cmds[2] == "yes") or (cmds[2] == "1")
                        res = await mc.commands.set_multi_acks(ma)
                        if res.type == EventType.ERROR:
                            output_str += f"Error : {res}{end}"
                        else :
                            output_str += f"multi_acks: {ma}{end}"
                    case "auto_update_contacts":
                        auc = (cmds[2] == "on") or (cmds[2] == "true") or (cmds[2] == "yes") or (cmds[2] == "1")
                        mc.auto_update_contacts=auc
                    case "telemetry_mode_base":
                        if (cmds[2] == "2") or (cmds[2].startswith("al")) or (cmds[2] == "yes") or (cmds[2] == "on") :
                            mode = 2
                        elif (cmds[2] == "1") or (cmds[2] == "selected") or (cmds[2] == "dev") :
                            mode = 1
                        else :
                            mode = 0
                        res = await mc.commands.set_telemetry_mode_base(mode)
                        if res.type == EventType.ERROR:
                            output_str += f"Error : {res}{end}"
                        else:
                            output_str += f"telemetry mode: {mode}{end}"
                    case "telemetry_mode_loc":
                        if (cmds[2] == "2") or (cmds[2].startswith("al")) or (cmds[2] == "yes") or (cmds[2] == "on") :
                            mode = 2
                        elif (cmds[2] == "1") or (cmds[2] == "selected") or (cmds[2].startswith("dev")) :
                            mode = 1
                        else :
                            mode = 0
                        res = await mc.commands.set_telemetry_mode_loc(mode)
                        if res.type == EventType.ERROR:
                            output_str += f"Error : {res}{end}"
                        else:
                            output_str += f"telemetry mode for location: {mode}{end}"
                    case "telemetry_mode_env":
                        if (cmds[2] == "2") or (cmds[2].startswith("al")) or (cmds[2] == "yes") or (cmds[2] == "on") :
                            mode = 2
                        elif (cmds[2] == "1") or (cmds[2] == "selected") or (cmds[2].startswith("dev")) :
                            mode = 1
                        else :
                            mode = 0
                        res = await mc.commands.set_telemetry_mode_env(mode)
                        if res.type == EventType.ERROR:
                            output_str += f"Error : {res}{end}"
                        else:
                            output_str += f"telemetry mode for env: {mode}{end}"
                    case "advert_loc_policy":
                        if (cmds[2] == "1") or (cmds[2] == "share") :
                            policy = 1
                        else :
                            policy = 0
                        res = await mc.commands.set_advert_loc_policy(policy)
                        if res.type == EventType.ERROR:
                            output_str += f"Error : {res}{end}"
                        else:
                            output_str += f"Policy for adv_loc: {policy}{end}"
                    case "default_scope":
                        res = await mc.commands.set_default_flood_scope(cmds[2])
                        if res.type == EventType.ERROR:
                            output_str += f"Error : {res}{end}"
                        else:
                            output_str += f"Default scope set{end}"
                    case _: # custom var
                        if cmds[1].startswith("_") :
                            vname = cmds[1][1:]
                        else:
                            vname = cmds[1]
                        res = await mc.commands.set_custom_var(vname, cmds[2])
                        if res.type == EventType.ERROR:
                            logger.debug(f"No config found by that {res}, trying to exec line as cli")
                            return (None, output_str)
                        elif json_output :
                            output_str += json.dumps({"result" : "set", "var" : vname, "value" : cmds[2]})+end
                        else :
                            output_str += f"Var {vname} set to {cmds[2]}{end}"

            case "get" :
                argnum = 1
                match cmds[1]:
                    case "help":
                        get_help_for("get")
                    case "lc_output_format":
                        if json_output :
                            output_str += json.dumps({"lc_output_format": LC_OUTPUT_FORMAT})+end
                        else:
                            output_str += f"lc_output_format: {LC_OUTPUT_FORMAT}{end}"
                    case "lc_sort_order":
                        if json_output :
                            output_str += json.dumps({"lc_sort_order": LC_SORT_ORDER})+end
                        else:
                            output_str += f"lc_sort_order: \"{LC_SORT_ORDER}\"{end}"
                    case "max_flood_attempts":
                        if json_output :
                            output_str += json.dumps({"max_flood_attempts" : msg_ack.max_flood_attempts})+end
                        else:
                            output_str += f"max_flood_attempts: {msg_ack.max_flood_attempts}{end}"
                    case "flood_after":
                        if json_output :
                            output_str += json.dumps({"flood_after" : msg_ack.flood_after})+end
                        else:
                            output_str += f"flood_after: {msg_ack.flood_after}{end}"
                    case "classic_prompt":
                        if json_output :
                            output_str += json.dumps({"classic_prompt" : interactive_loop.classic})+end
                        else:
                            output_str += f"{'on' if interactive_loop.classic else 'off'}{end}"
                    case "json_msgs":
                        if json_output :
                            output_str += json.dumps({"json_msgs" : handle_message.json_output})+end
                        else:
                            output_str += f"{'on' if handle_message.json_output else 'off'}{end}"
                    case "display_channel_data":
                        if json_output :
                            output_str += json.dumps({"display_channel_data" : process_event_message.display_channel_data})+end
                        else:
                            output_str += f"{'on' if process_event_message.display_channel_data else 'off'}{end}"
                    case "color":
                        if json_output :
                            output_str += json.dumps({"color" : process_event_message.color})+end
                        else:
                            output_str += f"{'on' if process_event_message.color else 'off'}{end}"
                    case "print_timestamp":
                        if json_output :
                            output_str += json.dumps({"timestamp" : process_event_message.timestamp})+end
                        else:
                            output_str += f"{process_event_message.timestamp}{end}"
                    case "json_log_rx":
                        if json_output :
                            output_str += json.dumps({"json_log_rx" : handle_log_rx.json_log_rx})+end
                        else:
                            output_str += f"{'on' if handle_log_rx.json_log_rx else 'off'}{end}"
                    case "channel_echoes":
                        if json_output :
                            output_str += json.dumps({"channel_echoes" : handle_log_rx.channel_echoes})+end
                        else:
                            output_str += f"{'on' if handle_log_rx.channel_echoes else 'off'}{end}"
                    case "advert_echoes":
                        if json_output :
                            output_str += json.dumps({"advert_echoes" : handle_log_rx.advert_echoes})+end
                        else:
                            output_str += f"{'on' if handle_log_rx.advert_echoes else 'off'}{end}"
                    case "echo_unk_chans":
                        if json_output :
                            output_str += json.dumps({"echo_unk_chans" : handle_log_rx.echo_unk_chans})+end
                        else:
                            output_str += f"{'on' if handle_log_rx.echo_unk_chans else 'off'}{end}"
                    case "print_adverts":
                        if json_output :
                            output_str += json.dumps({"print_adverts" : handle_advert.print_adverts})+end
                        else:
                            output_str += f"{'on' if handle_advert.print_adverts else 'off'}{end}"
                    case "print_path_updates":
                        if json_output :
                            output_str += json.dumps({"print_path_updates" : handle_path_update.print_path_updates})+end
                        else:
                            output_str += f"{'on' if handle_path_update.print_path_updates else 'off'}{end}"
                    case "print_new_contacts":
                        if json_output :
                            output_str += json.dumps({"print_new_contacts" : handle_new_contact.print_new_contacts})+end
                        else:
                            output_str += f"{'on' if handle_new_contact.print_new_contacts else 'off'}{end}"
                    case "focus":
                        if json_output :
                            output_str += json.dumps({"focus" : process_event_message.focus})+end
                        else:
                            output_str += f"{'on' if process_event_message.focus else 'off'}{end}"
                    case "print_snr":
                        if json_output :
                            output_str += json.dumps({"print_snr" : process_event_message.print_snr})+end
                        else:
                            output_str += f"{'on' if process_event_message.print_snr else 'off'}{end}"
                    case "print_scope":
                        if json_output :
                            output_str += json.dumps({"print_scope" : process_event_message.print_scope})+end
                        else:
                            output_str += f"{'on' if process_event_message.print_scope else 'off'}{end}"
                    case "name":
                        await mc.commands.send_appstart()
                        if json_output :
                            output_str += json.dumps(mc.self_info["name"])+end
                        else:
                            output_str += mc.self_info["name"] + end
                    case "tx":
                        await mc.commands.send_appstart()
                        if json_output :
                            output_str += json.dumps(mc.self_info["tx_power"])+end
                        else:
                            output_str += str(mc.self_info["tx_power"]) + end
                    case "coords":
                        await mc.commands.send_appstart()
                        if json_output :
                            output_str += json.dumps({"lat": mc.self_info["adv_lat"], "lon":mc.self_info["adv_lon"]})+end
                        else:
                            output_str += f"{mc.self_info['adv_lat']},{mc.self_info['adv_lon']}{end}"
                    case "lat":
                        await mc.commands.send_appstart()
                        if json_output :
                            output_str += json.dumps({"lat": mc.self_info["adv_lat"]})+end
                        else:
                            output_str += f"{mc.self_info['adv_lat']}{end}"
                    case "lon":
                        await mc.commands.send_appstart()
                        if json_output :
                            output_str += json.dumps({"lon": mc.self_info["adv_lon"]})+end
                        else:
                            output_str += f"{mc.self_info['adv_lon']}{end}"
                    case "radio":
                        await mc.commands.send_appstart()
                        radio = {"radio_freq": mc.self_info["radio_freq"],
                                "radio_bw":   mc.self_info["radio_bw"],
                                "radio_sf":   mc.self_info["radio_sf"],
                                "radio_cr":   mc.self_info["radio_cr"]}

                        res = await mc.commands.send_device_query()
                        if res.type != EventType.ERROR :
                            if "repeat" in res.payload:
                                radio["repeat"] = res.payload["repeat"]

                        if json_output :
                            output_str += json.dumps(radio)+end
                        else:
                            output_str += f"{radio['radio_freq']},{radio['radio_bw']},{radio['radio_sf']},{radio['radio_cr']}"
                            if "repeat" in radio:
                                output_str += f",{'on' if radio['repeat'] else 'off'}{end}"
                            else:
                                output_str += end
                    case "repeat":
                        res = await mc.commands.send_device_query()
                        logger.debug(res)
                        if res.type == EventType.ERROR :
                            output_str += f"ERROR: {res}{end}"
                        elif json_output :
                            output_str += json.dumps(res.payload, indent=4)+end
                        else :
                            if "repeat" in res.payload :
                                output_str += f"Repeat: {'on' if res.payload['repeat'] else 'off'}{end}"
                            else:
                                output_str += f"Can't repeat{end}"
                    case "path_hash_mode"|"path.hash.mode":
                        res = await mc.commands.send_device_query()
                        logger.debug(res)
                        if res.type == EventType.ERROR :
                            output_str += f"ERROR: {res}{end}"
                        elif json_output :
                            output_str += json.dumps(res.payload, indent=4)+end
                        else :
                            if "path_hash_mode" in res.payload :
                                output_str += f"{res.payload['path_hash_mode']}{end}"
                            else:
                                output_str += f"Not available{end}"
                    case "bat" :
                        res = await mc.commands.get_bat()
                        logger.debug(res)
                        if res.type == EventType.ERROR:
                            output_str += f"Error getting bat {res}{end}"
                        elif json_output :
                            output_str += json.dumps(res.payload, indent=4)+end
                        else:
                            output_str += f"Battery level : {res.payload['level']}{end}"
                    case "private_key":
                        res = await mc.commands.export_private_key()
                        logger.debug(res)
                        if res.type == EventType.ERROR:
                            output_str += f"Error exporting private key {res}{end}"
                        elif json_output :
                            res.payload["private_key"] = res.payload["private_key"].hex()
                            output_str += json.dumps(res.payload)+end
                        else:
                            output_str += f"Private key: {res.payload['private_key'].hex()}{end}"
                    case "fstats" :
                        res = await mc.commands.get_bat()
                        logger.debug(res)
                        if res.type == EventType.ERROR or not "used_kb" in res.payload:
                            output_str += f"Error getting fs stats {res}{end}"
                        elif json_output :
                            output_str += json.dumps(res.payload, indent=4)+end
                        else:
                            output_str += f"Using {res.payload['used_kb']}kB of {res.payload['total_kb']}kB{end}"
                    case "multi_acks" :
                        await mc.commands.send_appstart()
                        if json_output :
                            output_str += json.dumps({"multi_acks" : mc.self_info["multi_acks"]})+end
                        else :
                            output_str += f"multi_acks: {mc.self_info['multi_acks']}{end}"
                    case "manual_add_contacts" :
                        await mc.commands.send_appstart()
                        if json_output :
                            output_str += json.dumps({"manual_add_contacts" : mc.self_info["manual_add_contacts"]})+end
                        else :
                            output_str += f"manual_add_contacts: {mc.self_info['manual_add_contacts']}{end}"
                    case "autoadd_config" :
                        res = await mc.commands.get_autoadd_config()
                        if res is None or res.type == EventType.ERROR:
                            logger.error("Can't get autoadd_config")
                        else :
                            output_str += f"0x{res.payload['config']:02x}{end}"
                    case "telemetry_mode_base" :
                        await mc.commands.send_appstart()
                        if json_output :
                            output_str += json.dumps({"telemetry_mode_base" : mc.self_info["telemetry_mode_base"]})+end
                        else :
                            output_str += f"telemetry_mode_base: {mc.self_info['telemetry_mode_base']}{end}"
                    case "telemetry_mode_loc" :
                        await mc.commands.send_appstart()
                        if json_output :
                            output_str += json.dumps({"telemetry_mode_loc" : mc.self_info["telemetry_mode_loc"]})+end
                        else :
                            output_str += f"telemetry_mode_loc: {mc.self_info['telemetry_mode_loc']}{end}"
                    case "telemetry_mode_env" :
                        await mc.commands.send_appstart()
                        if json_output :
                            output_str += json.dumps({"telemetry_mode_env" : mc.self_info["telemetry_mode_env"]})+end
                        else :
                            output_str += f"telemetry_mode_env: {mc.self_info['telemetry_mode_env']}{end}"
                    case "advert_loc_policy" :
                        await mc.commands.send_appstart()
                        if json_output :
                            output_str += json.dumps({"advert_loc_policy" : mc.self_info["adv_loc_policy"]})+end
                        else :
                            output_str += f"advert_loc_policy: {mc.self_info['adv_loc_policy']}{end}"
                    case "auto_update_contacts" :
                        if json_output :
                            output_str += json.dumps({"auto_update_contacts" : mc.auto_update_contacts})+end
                        else :
                            output_str += f"auto_update_contacts: {'on' if mc.auto_update_contacts else 'off'}{end}"
                    case "custom" :
                        res = await mc.commands.get_custom_vars()
                        logger.debug(res)
                        if res.type == EventType.ERROR :
                            if json_output :
                                output_str += json.dumps(res)+end
                            else :
                                logger.error("Couldn't get custom variables")
                        else :
                            output_str += json.dumps(res.payload, indent=4)+end
                    case "stats_core":
                        res = await mc.commands.get_stats_core()
                        logger.debug(res)
                        if res.type == EventType.ERROR:
                            logger.error("Couldn't get stats")
                        else:
                            output_str += json.dumps(res.payload, indent=4)+end
                    case "stats_radio":
                        res = await mc.commands.get_stats_radio()
                        logger.debug(res)
                        if res.type == EventType.ERROR:
                            logger.error("Couldn't get stats")
                        else:
                            output_str += json.dumps(res.payload, indent=4)+end
                    case "stats_packets":
                        res = await mc.commands.get_stats_packets()
                        logger.debug(res)
                        if res.type == EventType.ERROR:
                            logger.error("Couldn't get stats")
                        else:
                            output_str += json.dumps(res.payload, indent=4)+end
                    case "stats"|"status":
                        stats = {}
                        res = await mc.commands.get_stats_core()
                        stats.update(res.payload)
                        if res.type == EventType.ERROR:
                            logger.error("Couldn't get core stats")
                        else:
                            stats.update(res.payload)
                        res = await mc.commands.get_stats_radio()
                        if res.type == EventType.ERROR:
                            logger.error("Couldn't get radio stats")
                        else:
                            stats.update(res.payload)
                        res = await mc.commands.get_stats_packets()
                        if res.type == EventType.ERROR:
                            logger.error("Couldn't get packets stats")
                        else:
                            stats.update(res.payload)
                        output_str += json.dumps(stats, indent=4)+end
                    case "allowed_repeat_freq" :
                        res = await mc.commands.get_allowed_repeat_freq()
                        output_str += json.dumps(res.payload)+end
                    case "default_scope" :
                        res = await mc.commands.get_default_flood_scope()
                        output_str += json.dumps(res.payload)+end
                    case _ :
                        res = await mc.commands.get_custom_vars()
                        logger.debug(res)
                        if res.type == EventType.ERROR :
                            if json_output :
                                output_str += json.dumps(res)+end
                            else :
                                logger.error(f"Couldn't get custom variables")
                        else :
                            try:
                                if cmds[1].startswith("_"):
                                    vname = cmds[1][1:]
                                else:
                                    vname = cmds[1]
                                val = res.payload[vname]
                            except KeyError:
                                logger.debug(f"No config found by that name, trying to exec line as cli")
                                return (None, output_str)
                            else:
                                if json_output :
                                    output_str += json.dumps({"var" : vname, "value" : val})+end
                                else:
                                    output_str += val + end

            case "self_telemetry" | "t":
                res = await mc.commands.get_self_telemetry()
                logger.debug(res)
                if res is None:
                    if json_output :
                        output_str += json.dumps({"error" : "Timeout waiting telemetry"})+end
                    else:
                        output_str += "Timeout waiting telemetry" + end
                elif res.type == EventType.ERROR:
                    output_str += f"Error while requesting telemetry{end}"
                else :
                    output_str += json.dumps(res.payload, indent=4)+end

            case "get_channel":
                argnum = 1
                res = await get_channel(mc, cmds[1])
                if res is None:
                    output_str += f"Error while requesting channel info{end}"
                else:
                    output_str += str(res) + end

            case "get_channels"|"gc":
                res = await get_channels(mc)
                if json_output:
                    output_str += "["
                    first = True
                for c in mc.channels:
                    if c["channel_name"] != "":
                        if json_output:
                            if first:
                                first = False
                            else:
                                output_str += ",\n"
                            output_str += json.dumps(c)
                        else:
                            output_str += f"{c['channel_idx']}: {c['channel_name']} [{c['channel_secret']}]\n"
                if json_output:
                    output_str += "]" + end

            case "set_channel":
                argnum = 3
                if cmds[2].startswith("#") or len(cmds) == 3:
                    argnum = 2
                    res = await set_channel(mc, cmds[1], cmds[2])
                elif len(cmds[3]) != 32:
                    res = None
                else:
                    res = await set_channel(mc, cmds[1], cmds[2], bytes.fromhex(cmds[3]))
                if res is None:
                    output_str += f"Error setting channel{end}"

            case "add_channel":
                argnum = 2
                if cmds[1].startswith("#") or len(cmds) == 2:
                    argnum = 1
                    res = await set_channel(mc, "", cmds[1])
                elif len(cmds[2]) != 32:
                    res = None
                else:
                    res = await set_channel(mc, "", cmds[1], bytes.fromhex(cmds[2]))
                if res is None:
                    output_str += f"Error adding channel{end}"

            case "remove_channel":
                argnum = 1
                res = await set_channel(mc, cmds[1], "", bytes.fromhex(16*"00"))
                if res is None:
                    output_str += f"Error deleting channel{end}"

            case "scope":
                argnum = 1
                res = await set_scope(mc, cmds[1])
                if res is None:
                    output_str += f"Error while setting scope{end}"

            case "add_known_scopes":
                argnum = 1 # scopes to add, separated by a comma
                scopes = cmds[1].split(',')
                for s in scopes:
                    if not s.startswith('#'):
                        s = '#' + s
                    mc.add_known_scope(s)

            case "reboot" :
                res = await mc.commands.reboot()
                logger.debug(res)
                if json_output :
                    output_str += json.dumps(res.payload, indent=4)+end

            case "msg" | "m" | "{" : # sends to a contact from name
                argnum = 2
                dest = None

                wait_ack = False

                args = cmds[1:]
                while len(args) > 0 and args[0][0] == "-":
                    argnum += 1
                    if len(args[0]) <= 1: # just a dash
                        args=args[1:]
                        continue
                    a = args[0][1:]
                    if a[0] == "a": # wait for an ack
                        wait_ack = True

                    args = args[1:]

                if len(args[0]) >= 12: # possibly an hex prefix
                    try:
                        dest = bytes.fromhex(args[0])
                    except ValueError:
                        dest = None

                if dest is None:
                    dest = await get_contact_from_arg(mc, args[0])

                if dest is None:
                    if json_output :
                        output_str += json.dumps({"error" : "unknown destination", "dest" : args[0]})+end
                    else:
                        output_str += f"Unknown destination {args[0]}{end}"

                elif wait_ack:
                    ack = await msg_ack(mc, dest, args[1])
                    if not ack:
                        if json_output:
                            output_str += json.dumps({"ack" : ack})+end
                        else:
                            output_str += f"No ack received{end}"
                else:
                    res = await send_msg(mc, dest, args[1])
                    logger.debug(res)
                    if res.type == EventType.ERROR:
                        output_str += f"Error sending message: {res}{end}"
                    elif json_output :
                        output_str += json.dumps(res.payload, indent=4)+end

            case "chan"|"ch" :
                argnum = 2
                if cmds[1].isnumeric() :
                    nb = int(cmds[1])
                else:
                    chan = await get_channel_by_name(mc, cmds[1])
                    if chan is None:
                        nb = None
                    else:
                        nb = chan['channel_idx']
                if nb is None:
                    logger.error("Invalid channel")
                else:
                    res = await send_chan_msg(mc, nb, cmds[2])
                    logger.debug(res)
                    if res.type == EventType.ERROR:
                        output_str += f"Error sending message: {res}{end}"
                    elif json_output :
                        output_str += json.dumps(res.payload, indent=4)+end

            case "chan_data" :
                argnum = 3 # [-p path:hash_mode] chan datatype payload 
                path_hash_mode = 0
                path = None

                args = cmds[1:]
                while len(args) > 0 and args[0][0] == "-":
                    arg = args[0]

                    if arg.startswith("-p"): # path comes as hex string with mode after `:`
                        path_str = arg[2:]
                        if ":" in path_str:
                            path_hash_mode = int(path_str.split(":")[1])
                        if path_str.split(":")[0] == "0": # 0-hop message
                            path = bytes([])
                        else:
                            path = bytes.fromhex(path_str.split(":")[0])

                    argnum += 1
                    args = args[1:] # next argument

                if args[0].isnumeric() :
                    nb = int(args[0])
                else:
                    chan = await get_channel_by_name(mc, args[0])
                    if chan is None:
                        nb = None
                    else:
                        nb = chan['channel_idx']
                if nb is None:
                    logger.error("Invalid channel")
                else:
                    res = await mc.commands.send_channel_data(
                        nb, int(args[1],0), bytes.fromhex(args[2]),
                        path = path, path_hash_mode = path_hash_mode)
                    logger.debug(res)
                    if res.type == EventType.ERROR:
                        output_str += f"Error sending chan data: {res}{end}"
                    elif json_output :
                        output_str += json.dumps(res.payload, indent=4)+end

            case "public" | "dch" : # default chan
                argnum = 1
                res = await send_chan_msg(mc, 0, cmds[1])
                logger.debug(res)
                if res.type == EventType.ERROR:
                    output_str += f"Error sending message: {res}{end}"
                elif json_output :
                    output_str += json.dumps(res.payload, indent=4)+end

            case "cmd" | "c" | "[" :
                argnum = 2
                dest = None

                # force getting contacts, as we don't know the type
                # might add rpt_cmd that assumes the contact is a repeater
                dest = await get_contact_from_arg(mc, cmds[1])

                if dest is None:
                    if json_output :
                        output_str += json.dumps({"error" : "contact destination", "dest" : cmds[1]})+end
                    else:
                        output_str += f"Unknown destination {cmds[1]}{end}"

                else:
                    res = await send_cmd(mc, dest, cmds[2])
                    logger.debug(res)
                    if res.type == EventType.ERROR:
                        output_str += f"Error sending cmd: {res}{end}"
                    elif json_output :
                        output_str += json.dumps(res.payload, indent=4)+end

            case "trace" | "tr":
                argnum = 1
                path = cmds[1]
                flags = None # by default compute flags from path (when comma separated)
                if not "," in path:
                    if ":" in path:
                        flags = int(path.split(":")[1])
                        path = path.split(":")[0]
                    path = bytes.fromhex(path) # we can directly send a bytes

                res = await mc.commands.send_trace(path=path, flags=flags)
                if res and res.type != EventType.ERROR:
                    tag= int.from_bytes(res.payload['expected_ack'], byteorder="little")
                    timeout = res.payload["suggested_timeout"] / 1000 * 1.2
                    ev = await mc.wait_for_event(EventType.TRACE_DATA,
                        attribute_filters={"tag": tag},
                        timeout=timeout)
                    if ev is None:
                        if json_output:
                            output_str += json.dumps({"error" : "timeout waiting trace"})+end
                        else :
                            output_str += f"Timeout waiting trace for path {cmds[1]}" + end
                    elif ev.type == EventType.ERROR:
                        if json_output:
                            output_str += json.dumps(ev.payload) + end
                        else :
                            output_str += "Error waiting trace" + end
                    else:
                        if json_output:
                            output_str += json.dumps(ev.payload, indent=2) + end
                        else :
                            color = process_event_message.color
                            classic = interactive_loop.classic or not color
                            output_str += " "
                            for t in ev.payload["path"]:
                                if classic :
                                    output_str += "→"
                                else:
                                    output_str += f"{ANSI_INVERT}"
                                snr = t['snr']
                                if color:
                                    if snr >= 10 :
                                        output_str += ANSI_BGREEN
                                    elif snr <= 0:
                                        output_str += ANSI_BRED
                                    else :
                                        output_str += ANSI_BGRAY
                                output_str += f"{snr:.2f}"
                                if classic :
                                    output_str += "→"
                                else :
                                    output_str += f"{ANSI_NORMAL}{ARROW_HEAD}"
                                if color:
                                    output_str += ANSI_END
                                if "hash" in t:
                                    output_str += f"[{t['hash']}]"
                            output_str += end

            case "login" | "l" :
                argnum = 2
                contact = await get_contact_from_arg(mc, cmds[1])

                if contact is None: # still none ? contact not found
                    if json_output :
                        output_str += json.dumps({"error" : "contact unknown", "name" : cmds[1]})+end
                    else:
                        output_str += f"Unknown contact {cmds[1]}{end}"
                else:
                    password = cmds[2]
                    if password == "$":
                        sess = PromptSession("Password: ", is_password=True)
                        password = await sess.prompt_async()

                    timeout = 0 if not "timeout" in contact else contact["timeout"]
                    res = await mc.commands.send_login_sync(contact, password, timeout = timeout)
                    logger.debug(res)
                    if res is None:
                        output_str += f"Login failed : Error or Timeout waiting response{end}"
                    elif json_output :
                        if res.type == EventType.LOGIN_SUCCESS:
                            output_str += json.dumps({"login_success" : True}, indent=4)+end
                        else:
                            output_str += json.dumps({"login_success" : False, "error" : "login failed"}, indent=4)+end
                    else:
                        if res.type == EventType.LOGIN_SUCCESS:
                            output_str += "Login success" + end
                        else:
                            output_str += "Login failed" + end

            case "logout" :
                argnum = 1
                contact = await get_contact_from_arg(mc, cmds[1])
                if contact is None:
                    if json_output :
                        output_str += json.dumps({"error" : "unknown contact"})+end
                    else:
                        output_str += f"Unknown contact {cmds[1]}{end}"
                else:
                    res = await mc.commands.send_logout(contact)
                    logger.debug(res)
                    if res.type == EventType.ERROR:
                        output_str += f"Error while logout: {res}{end}"
                    elif json_output :
                        output_str += json.dumps(res.payload)+end
                    else:
                        output_str += "Logout ok" + end

            case "contact_timeout" :
                argnum = 2
                contact = await get_contact_from_arg(mc, cmds[1])
                if contact is None:
                    if json_output :
                        output_str += json.dumps({"error" : "unknown contact"})+end
                    else:
                        output_str += f"Unknown contact {cmds[1]}{end}"
                else:
                    contact["timeout"] = parse_duration(cmds[2])

            case "disc_path" | "dp" :
                argnum = 1
                contact = await get_contact_from_arg(mc, cmds[1])
                if contact is None:
                    if json_output :
                        output_str += json.dumps({"error" : "unknown contact"})+end
                    else:
                        output_str += f"Unknown contact {cmds[1]}{end}"
                else:
                    res = await discover_path(mc, contact)
                    if res is None:
                        output_str += f"Error while discovering path{end}"
                    else:
                        if json_output :
                            output_str += json.dumps(res, indent=4)+end
                        else:
                            if "error" in res :
                                output_str += f"Timeout while discovering path{end}"
                            else:
                                outp = res['out_path']
                                outp = outp if outp != "" else "direct"
                                inp = res['in_path']
                                inp = inp if inp != "" else "direct"
                                output_str += f"Path for {contact['adv_name']}: out {outp}, in {inp}{end}"

            case "node_discover"|"nd" :
                argnum = 0
                types = 0xFF
                prefix_only = True
                filter_args = False

                args = cmds[1:]
                while len(args) > 0 and args[0][0] == "-": # Breaking change ... 

                    if args[0].startswith('-f'): # -f or -full
                        prefix_only = False

                    if args[0].startswith('-t'): # same as before but with -t
                        arg = args[0][2:]
                        if not filter_args:
                            filter_args = True
                            types = 0

                        try: # try to decode type as int
                            types = int(arg)
                        except ValueError:
                            if "all" in arg:
                                types = 0xFF
                            else :
                                if "rep" in arg or "rpt" in arg:
                                    types = types | 4
                                if "cli" in arg or "comp" in arg:
                                    types = types | 2
                                if "room" in arg:
                                    types = types | 8
                                if "sens" in arg:
                                    types = types | 16

                    argnum += 1
                    args = args[1:]

                res = await mc.commands.send_node_discover_req(types, prefix_only=prefix_only)
                if res is None or res.type == EventType.ERROR:
                    output_str += "Error sending discover request" + end
                else:
                    exp_tag = res.payload["tag"].to_bytes(4, "little").hex()
                    dn = []
                    LAST_DISCOVERED_NODES = []
                    while True:
                        r = await mc.wait_for_event(
                            EventType.DISCOVER_RESPONSE,
                            attribute_filters={"tag":exp_tag},
                            timeout = 5
                        )
                        if r is None or r.type == EventType.ERROR:
                            break
                        else:
                            n = r.payload
                            dn.append(n)
                            if len(n['pubkey']) == 64:
                                contact = mc.get_contact_by_key_prefix(n['pubkey'])
                                if contact is None:
                                    LAST_DISCOVERED_NODES.append(n)

                    if json_output:
                        output_str += json.dumps(dn)+end
                    else:
                        await mc.ensure_contacts()
                        output_str += f"Discovered {len(dn)} nodes:{end}"
                        for n in dn:
                            try :
                                name = f"{n['pubkey'][0:6]} {mc.get_contact_by_key_prefix(n['pubkey'])['adv_name']}"
                            except TypeError:
                                name = n["pubkey"][0:16]
                            if n['node_type'] >= len(CONTACT_TYPENAMES):
                                type = f"t:{n['node_type']}"
                            else:
                                type = CONTACT_TYPENAMES[n['node_type']]

                            output_str += f" {name:28} {type:>4} SNR: {n['SNR_in']:6,.2f}->{n['SNR']:6,.2f} RSSI: ->{n['RSSI']:4}\n"

            case "list_discovered" :
                output_str += json.dumps(LAST_DISCOVERED_NODES, indent=4) + end

            case "add_discovered" :
                name = None
                args = cmds[1:]
                add_all = False
                argnum = 1

                while len(args) > 0 and args[0][0] == "-":
                    if args[0].startswith('-n'): # name
                        name = args[0][2:]

                    if args[0].startswith('-a'):
                        add_all = True
                        argnum = argnum - 1

                    argnum += 1
                    args = args[1:]

                if not add_all:
                    prefix = args[0]
                nodes = 0
                jout = []
                for n in LAST_DISCOVERED_NODES[:]:
                    if add_all or n['pubkey'].startswith(prefix):
                        LAST_DISCOVERED_NODES.remove(n)
                        if add_all or name is None:
                            name = n['pubkey'][0:8]
                        contact = {
                            "public_key": n['pubkey'],
                            "type" : n['node_type'],
                            "flags" : 0,
                            "out_path_len" : -1,
                            "out_path" : "",
                            "out_path_hash_mode" : 0,
                            "adv_name" : name,
                            "adv_lat" : 0,
                            "adv_lon" : 0,
                            "last_advert" : 0,
                        }
                        res = await mc.commands.update_contact(contact)
                        logger.debug(res)
                        if res.type == EventType.ERROR:
                            output_str += f"Error adding contact: {res}\n"
                        else :
                            jout.append(json.dumps({'name':name, 'pubkey':n['pubkey'], 'type':n['node_type']}))

                await mc.commands.get_contacts() # reload contacts
                output_str += json.dumps([json.loads(x) for x in jout]) + end

            case "req_regions"|"rr":
                argnum = 1
                await mc.ensure_contacts()
                contact = await get_contact_from_arg(mc, cmds[1])
                if contact is None:
                    if json_output :
                        output_str += json.dumps({"error" : "unknown contact"})+end
                    else:
                        output_str += f"Unknown contact {cmds[1]}{end}"
                else:
                    timeout = 0 if not "timeout" in contact else contact["timeout"]
                    res = strip_controls(await mc.commands.req_regions_sync(contact, timeout), True)
                    if res is None :
                        if json_output :
                            output_str += json.dumps({"error" : "Getting data"})+end
                        else:
                            output_str += "Error getting data" + end
                    else :
                        if json_output :
                            output_str += json.dumps({"repeater": contact["adv_name"], "regions": res})+end
                        else :
                            output_str += f"{contact['adv_name']} repeats {res}{end}"

            case "req_owner"|"ro":
                argnum = 1
                await mc.ensure_contacts()
                contact = await get_contact_from_arg(mc, cmds[1])
                if contact is None:
                    if json_output :
                        output_str += json.dumps({"error" : "unknown contact"})+end
                    else:
                        output_str += f"Unknown contact {cmds[1]}{end}"
                else:
                    timeout = 0 if not "timeout" in contact else contact["timeout"]
                    res = strip_controls(await mc.commands.req_owner_sync(contact, timeout))
                    if res is None :
                        if json_output :
                            output_str += json.dumps({"error" : "Getting data"})+end
                        else:
                            output_str += "Error getting data" + end
                    else :
                        if json_output:
                            output_str += json.dumps(res)+end
                        else:
                            if res["owner"] == "":
                                output_str += f"{res['name']} has no owner set{end}"
                            else:
                                output_str += f"{res['name']} is owned by {res['owner']}{end}"

            case "req_owner_info"|"roi":
                argnum = 1
                contact = await get_contact_from_arg(mc, cmds[1])
                if contact is None:
                    if json_output :
                        output_str += json.dumps({"error" : "unknown contact"})+end
                    else:
                        output_str += f"Unknown contact {cmds[1]}{end}"
                else:
                    timeout = 0 if not "timeout" in contact else contact["timeout"]
                    res = strip_controls(await mc.commands.req_owner_info_sync(contact, timeout))
                    if res is None :
                        if json_output :
                            output_str += json.dumps({"error" : "Getting data"})+end
                        else:
                            output_str += "Error getting data" + end
                    else :
                        if json_output:
                            output_str += json.dumps(res)+end
                        else:
                            output_str += f"{res['name']} runs firmware {res['firmware_version']}"
                            if res["owner"]:
                                output_str += f", owned by {res['owner']}"
                            output_str += end

            case "req_clock":
                argnum = 1
                await mc.ensure_contacts()
                contact = await get_contact_from_arg(mc, cmds[1])
                if contact is None:
                    if json_output :
                        output_str += json.dumps({"error" : "unknown contact"})+end
                    else:
                        output_str += f"Unknown contact {cmds[1]}{end}"
                else:
                    timeout = 0 if not "timeout" in contact else contact["timeout"]
                    res = await mc.commands.req_basic_sync(contact, timeout)
                    if res is None :
                        if json_output :
                            output_str += json.dumps({"error" : "Getting data"})+end
                        else:
                            output_str += "Error getting data" + end
                    else :
                        output_str += str(int.from_bytes(bytes.fromhex(res["data"][0:8]), byteorder="little", signed=False)) + end

            case "req_telemetry"|"rt" :
                argnum = 1
                await mc.ensure_contacts()
                contact = await get_contact_from_arg(mc, cmds[1])
                if contact is None:
                    if json_output :
                        output_str += json.dumps({"error" : "unknown contact"})+end
                    else:
                        output_str += f"Unknown contact {cmds[1]}{end}"
                else:
                    timeout = 0 if not "timeout" in contact else contact["timeout"]
                    res = await mc.commands.req_telemetry_sync(contact, timeout)
                    if res is None :
                        if json_output :
                            output_str += json.dumps({"error" : "Getting data"})+end
                        else:
                            output_str += "Error getting data" + end
                    else :
                        output_str += json.dumps({
                            "name": contact["adv_name"],
                            "pubkey_pre": contact["public_key"][0:16],
                            "lpp": res,
                        }, indent = 4) + end

            case "sub_telemetry" :
                argnum = 3
                await mc.ensure_contacts()
                contact = await get_contact_from_arg(mc, cmds[1])
                if contact is None:
                    if json_output :
                        output_str += json.dumps({"error" : "unknown contact"})+end
                    else:
                        output_str += f"Unknown contact {cmds[1]}{end}"
                else:
                    duration = int(parse_duration(cmds[2]))
                    if cmds[3].startswith('[') or cmds[3].startswith('{'): # json
                        min_deltas = json.loads(cmds[3])
                    else: # custom formating: chan:type:value,
                        min_deltas = []
                        for d in cmds[3].split(","):
                            fields = d.split(":")
                            if len(fields) < 3:
                                raise(ValueError(f"incorrect encoding for min_delta: {d}"))
                            try:
                                lpp_type = int(fields[1])
                            except ValueError:
                                lpp_type = fields[1]
                            min_deltas.append({
                                "channel": int(fields[0]),
                                "type": lpp_type,
                                "value": float(fields[2]),
                            })
                    timeout = 0 if not "timeout" in contact else contact["timeout"]
                    res = await mc.commands.telemetry_subscribe(contact, duration, min_deltas, timeout=timeout)
                    output_str += str(res) + end

            case "unsub_telemetry" :
                argnum = 1
                await mc.ensure_contacts()
                contact = await get_contact_from_arg(mc, cmds[1])
                if contact is None:
                    if json_output :
                        output_str += json.dumps({"error" : "unknown contact"})+end
                    else:
                        output_str += f"Unknown contact {cmds[1]}{end}"
                else:
                    timeout = 0 if not "timeout" in contact else contact["timeout"]
                    res = await mc.commands.req_unsubscribe_sync(contact)
                    output_str += "OK" if res else "ERROR"
                    output_str += end

            case "req_status"|"rs" :
                argnum = 1
                contact = await get_contact_from_arg(mc, cmds[1])
                if contact is None:
                    if json_output :
                        output_str += json.dumps({"error" : "unknown contact"})+end
                    else:
                        output_str += f"Unknown contact {cmds[1]}{end}"
                else:
                    timeout = 0 if not "timeout" in contact else contact["timeout"]
                    res = await mc.commands.req_status_sync(contact, timeout)
                    if res is None :
                        if json_output :
                            output_str += json.dumps({"error" : "Getting data"})+end
                        else:
                            output_str += "Error getting data" + end
                    else :
                        output_str += json.dumps(res, indent=4)+end

            case "req_mma" | "rm":
                argnum = 3
                await mc.ensure_contacts()
                contact = await get_contact_from_arg(mc, cmds[1])
                if contact is None:
                    if json_output :
                        output_str += json.dumps({"error" : "unknown contact"})+end
                    else:
                        output_str += f"Unknown contact {cmds[1]}{end}"
                else:
                    from_secs = int(parse_duration(cmds[2], "m")) # minutes by default, same as tdeck
                    to_secs = int(parse_duration(cmds[3], "m"))
                    timeout = 0 if not "timeout" in contact else contact["timeout"]
                    res = await mc.commands.req_mma_sync(contact, from_secs, to_secs, timeout)
                    if res is None :
                        if json_output :
                            output_str += json.dumps({"error" : "Getting data"})+end
                        else:
                            output_str += "Error getting data" + end
                    else :
                        output_str += json.dumps(res, indent=4)+end

            case "req_acl"|"ra" :
                argnum = 1
                contact = await get_contact_from_arg(mc, cmds[1])
                if contact is None:
                    if json_output :
                        output_str += json.dumps({"error" : "unknown contact"})+end
                    else:
                        output_str += f"Unknown contact {cmds[1]}{end}"
                else:
                    timeout = 0 if not "timeout" in contact else contact["timeout"]
                    res = await mc.commands.req_acl_sync(contact, timeout)
                    if res is None :
                        if json_output :
                            output_str += json.dumps({"error" : "Getting data"})+end
                        else:
                            output_str += "Error getting data" + end
                    else :
                        if json_output:
                            output_str += json.dumps(res, indent=4)+end
                        else:
                            first = True
                            for e in res:
                                if first :
                                    first = False
                                else:
                                    output_str += "\n"
                                name = f" [{e['key']}] "
                                ct = mc.get_contact_by_key_prefix(e['key'])
                                if ct is None:
                                    if mc.self_info["public_key"].startswith(e['key']):
                                        name += f"self"
                                else:
                                    name += f"{ct['adv_name']}"
                                output_str += f"{name}{ANSI_START}42G: {e['perm']:02x}"
                            output_str += end

            case "req_neighbours"|"rn" :
                argnum = 1
                contact = await get_contact_from_arg(mc, cmds[1])
                if contact is None:
                    if json_output :
                        output_str += json.dumps({"error" : "unknown contact"})+end
                    else:
                        output_str += f"Unknown contact {cmds[1]}{end}"
                else:
                    timeout = 0 if not "timeout" in contact else contact["timeout"]
                    res = await mc.commands.fetch_all_neighbours(contact, timeout=timeout)
                    if res is None :
                        if json_output :
                            output_str += json.dumps({"error" : "Getting data"})+end
                        else:
                            output_str += "Error getting data" + end
                    else :
                        if json_output:
                            output_str += json.dumps(res, indent=4)+end
                        else:
                            width = shutil.get_terminal_size(fallback=(80, 24)).columns
                            output_str += f"Got {res['results_count']} neighbours out of {res['neighbours_count']} from {contact['adv_name']}:"
                            if res['results_count'] > 0:
                                output_str += '\n'
                            first = True
                            for n in res['neighbours']:
                                if first :
                                    first = False
                                else:
                                    output_str += "\n"
                                ct = mc.get_contact_by_key_prefix(n["pubkey"])
                                if ct and width > 60 :
                                    name = f"[{n['pubkey'][0:8]}] {ct['adv_name']}"
                                    name = f"{name:30}{ANSI_START}31G"
                                elif ct :
                                    name = f"{ct['adv_name']}"
                                    name = f"{name:20}{ANSI_START}21G"
                                elif width > 60:
                                    name = f"[{n['pubkey']}]{ANSI_START}31G"
                                else:
                                    name = f"[{n['pubkey']}]{ANSI_START}21G"

                                t_s = n['secs_ago']
                                time_ago = f"{t_s}s"
                                if t_s / 86400 >= 1 : # result in days
                                    time_ago = f"{int(t_s/86400)}d ago{f' ({time_ago})' if width > 62 else ''}"
                                elif t_s / 3600 >= 1 : # result in days
                                    time_ago = f"{int(t_s/3600)}h ago{f' ({time_ago})' if width > 62 else ''}"
                                elif t_s / 60 >= 1 : # result in min
                                    time_ago = f"{int(t_s/60)}m ago{f' ({time_ago})' if width > 62 else ''}"

                                output_str += f" {name} {time_ago}, {n['snr']}dB{' SNR' if width > 66 else ''}"
                        output_str += end

            case "req_binary" :
                argnum = 2
                contact = await get_contact_from_arg(mc, cmds[1])
                if contact is None:
                    if json_output :
                        output_str += json.dumps({"error" : "unknown contact"})+end
                    else:
                        output_str += f"Unknown contact {cmds[1]}{end}"
                else:
                    timeout = 0 if not "timeout" in contact else contact["timeout"]
                    res = await mc.commands.req_binary(contact, bytes.fromhex(cmds[2]), timeout)
                    if res is None :
                        if json_output :
                            output_str += json.dumps({"error" : "Getting binary data"})+end
                        else:
                            output_str += "Error getting binary data" + end
                    else :
                        output_str += json.dumps(res)+end

            case "contacts" | "list" | "lc" | "reload_contacts" | "rc" :
                argnum = 0

                if cmd == "rc" or cmd == "reload_contacts" :
                    await mc.commands.get_contacts()
                else:
                    await mc.ensure_contacts(follow=True)

                sort_order = LC_SORT_ORDER
                display_types = LC_DISPLAY_TYPES
                output_format = LC_OUTPUT_FORMAT
                filter_flag = 0
                quiet = False
                display_total = True

                args = cmds[1:]
                while len(args) > 0 and args[0][0] == "-":
                    argnum += 1
                    if len(args[0]) <= 1: # just a dash
                        args=args[1:]
                        continue
                    a = args[0][1:]
                    if a[0] == "s": # sorting options
                        sort_order = a[1:]

                    elif a[0] == "f": # output format
                        output_format = a[1:]

                    elif a[0] == "t": # type
                        display_types = {TYPE_MAP[t] for t in a[1:] if t in TYPE_MAP}

                    elif a[0] == "b": # flag
                        filter_flag = int(a[1:], 0)

                    elif a[0] == "q": # quiet
                        quiet = True

                    elif a[0] == "l": # only displays contact list (no total)
                        display_total = False

                    args=args[1:]

                if not quiet:
                    res = mc.contacts
                    ct = list(res.values())

                    if "d" in output_format.lower() or "d" in sort_order.lower():
                        # calculate distance for each node (override previous val)
                        for c in ct:
                            c['distance'] = distance_between(mc.self_info, c)

                    if filter_flag > 0:
                        ct = [x for x in ct if x.get("flags", 0) & filter_flag]

                    if display_types != []:
                       ct = [x for x in ct if x.get("type") in display_types]

                    for s in reversed(sort_order):
                        if s not in SORTING_CRITERIA:
                            continue
                        keyfunc, reverse = SORTING_CRITERIA[s]
                        ct.sort(key=keyfunc, reverse=reverse)

                    if json_output : # json output historically prints the whole dict ...
                                     # if there were no args, print the dict else the list
                        if argnum == 0:
                            output_str += json.dumps(res, indent=4) + end
                        else:
                            output_str += json.dumps(ct, indent=4) + end
                    else :

                        for c in ct:
                            if c['out_path_len'] == -1:
                                path_str = "Flood"
                            elif c['out_path_len'] == 0:
                                path_str = "0 hop"
                            else:
                                phs = c['out_path_hash_mode'] + 1
                                plen = c['out_path_len']
                                path_str_in = c['out_path']
                                path_str = path_str_in[:2*phs]
                                for i in range(1,plen):
                                    path_str = path_str + "," + path_str_in[i*phs*2:(i+1)*2*phs]
                                #path_str = f"{c[1]['out_path']}:{c[1]['out_path_hash_mode']}"
                            output_str += f"{c['adv_name']:30} "
                            output_str += f"{ANSI_START}34G"
                            for i in output_format.lower():
                                if i == "t":
                                    output_str += f" {CONTACT_TYPENAMES[c['type']]:4}"
                                elif i == "k":
                                    output_str += f" {c['public_key'][:12]}"
                                elif i == "h":
                                    output_str += f" {path_str:12}"
                                elif i == "a":
                                    output_str += f" {time_ago_from_timestamp(c['last_advert']):>4}"
                                elif i == "m":
                                    output_str += f" {time_ago_from_timestamp(c['lastmod']):>4}"
                                elif i == "b":
                                    output_str += f" {c['flags']:02x}"
                                elif i == "d":
                                    output_str += f" {c['distance']:7.2f}km"
                            output_str += "\n"
                        if display_total:
                            output_str += f"> {len(ct)} from {len(mc.contacts)} contacts in device{end}"
                        # we may have an issue with display total if end is empty ...

            case "pending_contacts":
                if json_output:
                    output_str += json.dumps(mc.pending_contacts, indent=4)+end
                else:
                    first = True
                    for c in mc.pending_contacts.items():
                        if first:
                            first = False
                        else:
                            output_str += "\n"
                        output_str += f"{c[1]['adv_name']}: {c[1]['public_key']}"
                    output_str += end

            case "flush_pending":
                mc.flush_pending_contacts()

            case "add_pending":
                argnum = 1
                contact = mc.pop_pending_contact(cmds[1])
                if contact is None: # try to find by name
                    key = None
                    for c in mc.pending_contacts.items():
                        if c[1]['adv_name'] == cmds[1]:
                            key = c[1]['public_key']
                            contact = mc.pop_pending_contact(key)
                            break
                if contact is None:
                    if json_output:
                        output_str += json.dumps({"error":"Contact does not exist"})+end
                    else:
                        logger.error(f"Contact {cmds[1]} does not exist")
                else:
                    res = await mc.commands.add_contact(contact)
                    logger.debug(res)
                    if res.type == EventType.ERROR:
                        output_str += f"Error adding contact: {res}{end}"
                    else:
                        mc.contacts[contact["public_key"]]=contact
                        if json_output :
                            output_str += json.dumps(res.payload, indent=4)+end

            case "path":
                argnum = 1
                contact = await get_contact_from_arg(mc, cmds[1])
                if contact is None:
                    if json_output :
                        output_str += json.dumps({"error" : "contact unknown", "name" : cmds[1]})+end
                    else:
                        output_str += f"Unknown contact {cmds[1]}{end}"
                else:
                    path = contact["out_path"]
                    path_len = contact["out_path_len"]
                    if json_output :
                        output_str += json.dumps({"adv_name" : contact["adv_name"],
                            "out_path_hash_len" : contact["out_path_hash_len"],
                            "out_path_len" : path_len,
                            "out_path" : path}) + end
                    else:
                        if (path_len == 0) :
                            output_str += f"0 hop{end}"
                        elif (path_len == -1) :
                            output_str += f"Flood{end}"
                        else:
                            phs = contact['out_path_hash_mode']+1
                            path_str = path[:2*phs]
                            for i in range(1,path_len):
                                path_str = path_str + "," + path[i*phs*2:(i+1)*2*phs]
                            output_str += path_str

            case "contact_info" | "ci":
                argnum = 1
                res = await mc.ensure_contacts(follow=True)
                contact = await get_contact_from_arg(mc, cmds[1])
                if contact is None:
                    if json_output :
                        output_str += json.dumps({"error" : "contact unknown", "name" : cmds[1]})+end
                    else:
                        output_str += f"Unknown contact {cmds[1]}{end}"
                else:
                    output_str += json.dumps(contact, indent=4)+end

            case "add_contact" :
                argnum = 3 # key type name
                contact = {
                    "public_key": cmds[1],
                    "type" : int (cmds[2]),
                    "flags" : 0,
                    "out_path_len" : -1,
                    "out_path" : "",
                    "out_path_hash_mode" : 0,
                    "adv_name" : cmds[3],
                    "adv_lat" : 0,
                    "adv_lon" : 0,
                    "last_advert" : 0,
                }
                try:
                    res = await mc.commands.update_contact(contact)
                    logger.debug(res)
                    if res.type == EventType.ERROR:
                        output_str += f"Error adding contact: {res}{end}"
                    elif json_output :
                        output_str += json.dumps(res.payload, indent=4)+end
                    await mc.commands.get_contacts() # reload contacts
                except ValueError:
                    output_str += f"Error ! Command format add_contact key type name{end}"

            case "reset_advert_time":
                argnum = 1
                contact = await get_contact_from_arg(mc, cmds[1])
                contact['last_advert'] = 0
                res = await mc.commands.update_contact(contact)
                logger.debug(res)
                if res.type == EventType.ERROR:
                    output_str += f"Error while reseting last advert for: {cmds[1]}{end}"
                elif json_output :
                    output_str += json.dumps(res.payload, indent=4)+end

            case "change_path" | "cp":
                argnum = 2
                contact = await get_contact_from_arg(mc, cmds[1])
                if contact is None:
                    if json_output :
                        output_str += json.dumps({"error" : "contact unknown", "name" : cmds[1]})+end
                    else:
                        output_str += f"Unknown contact {cmds[1]}{end}"
                else:
                    path = cmds[2]
                    if path == "0":
                        path = ""
                    elif "," in path and not ":" in path: # deduce path_hash_size from first hash
                        path_hash_size = int(len(path.split(",")[0])/2)
                        path = path + f":{path_hash_size-1}"
                    path = path.replace(",","")
                    try:
                        res = await mc.commands.change_contact_path(contact, path)
                        logger.debug(res)
                        if res.type == EventType.ERROR:
                            output_str += f"Error setting path: {res}{end}"
                        elif json_output :
                            output_str += json.dumps(res.payload, indent=4)+end
                    except ValueError:
                        output_str += f"Bad path format {cmds[2]}{end}"

            case "change_flags" | "cf":
                argnum = 2
                contact = await get_contact_from_arg(mc, cmds[1])
                if contact is None:
                    if json_output :
                        output_str += json.dumps({"error" : "contact unknown", "name" : cmds[1]})+end
                    else:
                        output_str += f"Unknown contact {cmds[1]}{end}"
                else:
                    res = await mc.commands.change_contact_flags(contact, int(cmds[2], 0))
                    logger.debug(res)
                    if res.type == EventType.ERROR:
                        output_str += f"Error setting path: {res}{end}"
                    elif json_output :
                        output_str += json.dumps(res.payload, indent=4)+end

            case "reset_path" | "rp" :
                argnum = 1
                contact = await get_contact_from_arg(mc, cmds[1])
                if contact is None:
                    if json_output :
                        output_str += json.dumps({"error" : "contact unknown", "name" : cmds[1]})+end
                    else:
                        output_str += f"Unknown contact {cmds[1]}{end}"
                else:
                    res = await mc.commands.reset_path(contact)
                    logger.debug(res)
                    if res.type == EventType.ERROR:
                        output_str += f"Error resetting path: {res}{end}"
                    else:
                        if json_output :
                            output_str += json.dumps(res.payload, indent=4)+end
                        contact["out_path"] = ""
                        contact["out_path_len"] = -1

            case "advert_path" | "ap":
                argnum = 1
                contact = await get_contact_from_arg(mc, cmds[1])
                if contact is None and is_ambiguous(mc, cmds[1]):
                    return (raw[argnum+1:], output_str)
                if contact is None: # search in pending contacts
                    for c in mc.pending_contacts.items():
                        if c[1]['adv_name'] == cmds[1] or \
                            c[1]['public_key'].startswith(cmds[1]):
                            contact = c[1]['public_key']
                if contact is None:
                    contact = cmds[1] # use input from user
                res = await mc.commands.get_advert_path(contact)
                logger.debug(res)
                if res is None:
                    logger.error("couldn't send cmd")
                elif res.type == EventType.ERROR:
                    output_str += f"Error getting advert path : {res}{end}"
                else:
                    if json_output:
                        output_str += json.dumps(res.payload)+end
                    else :
                        path_len = res.payload['path_len']
                        if (path_len == 0) :
                            output_str += f"0 hop{end}"
                        elif (path_len == -1) :
                            output_str += f"Flood{end}"
                        else:
                            phs = res.payload['path_hash_mode']+1
                            path = res.payload['path']
                            path_str = path[:2*phs]
                            for i in range(1,path_len):
                                path_str = path_str + "," + path[i*phs*2:(i+1)*2*phs]
                            output_str += path_str + end

            case "share_contact" | "sc":
                argnum = 1
                contact = await get_contact_from_arg(mc, cmds[1])
                if contact is None:
                    if json_output :
                        output_str += json.dumps({"error" : "contact unknown", "name" : cmds[1]})+end
                    else:
                        output_str += f"Unknown contact {cmds[1]}{end}"
                else:
                    res = await mc.commands.share_contact(contact)
                    logger.debug(res)
                    if res.type == EventType.ERROR:
                        output_str += f"Error while sharing contact: {res}{end}"
                    elif json_output :
                        output_str += json.dumps(res.payload, indent=4)+end

            case "export_contact"|"ec":
                argnum = 1
                contact = await get_contact_from_arg(mc, cmds[1])
                if contact is None:
                    if json_output :
                        output_str += json.dumps({"error" : "contact unknown", "name" : cmds[1]})+end
                    else:
                        output_str += f"Unknown contact {cmds[1]}" + end
                else:
                    res = await mc.commands.export_contact(contact)
                    logger.debug(res)
                    if res.type == EventType.ERROR:
                        output_str += f"Error exporting contact: {res}{end}"
                    else:
                        if json_output :
                            output_str += json.dumps(res.payload)+end
                        else :
                            output_str += res.payload['uri'] + end

            case "import_contact"|"ic":
                argnum = 1
                if cmds[1].startswith("meshcore://") :
                    res = await mc.commands.import_contact(bytes.fromhex(cmds[1][11:]))
                    logger.debug(res)
                    if res.type == EventType.ERROR:
                        output_str += f"Error while importing contact: {res}{end}"
                    else:
                        logger.info("Contact successfully added")
                        await mc.commands.get_contacts()

            case "upload_contact" | "uc" :
                argnum = 1
                contact = await get_contact_from_arg(mc, cmds[1])
                if contact is None:
                    if json_output :
                        output_str += json.dumps({"error" : "contact unknown", "name" : cmds[1]})+end
                    else:
                        output_str += f"Unknown contact {cmds[1]}{end}"
                else:
                    res = await mc.commands.export_contact(contact)
                    logger.debug(res)
                    if res.type == EventType.ERROR:
                        output_str += f"Error exporting contact: {res}{end}"
                    else :
                        resp = requests.post("https://map.meshcore.dev/api/v1/nodes",
                                            json = {"links": [res.payload['uri']]})
                        if json_output :
                            output_str += json.dumps({"response": str(resp)})+end
                        else :
                            output_str += str(resp) + end

            case "card" :
                res = await mc.commands.export_contact()
                logger.debug(res)
                if res.type == EventType.ERROR:
                    output_str += f"Error exporting contact: {res}{end}"
                elif json_output :
                    output_str += json.dumps(res.payload)+end
                else :
                    output_str += res.payload['uri'] + end

            case "upload_card" :
                res = await mc.commands.export_contact()
                logger.debug(res)
                if res.type == EventType.ERROR:
                    output_str += f"Error exporting contact: {res}{end}"
                else :
                    resp = requests.post("https://map.meshcore.dev/api/v1/nodes",
                                         json = {"links": [res.payload['uri']]})
                    if json_output :
                        output_str += json.dumps({"response": str(resp)})+end
                    else :
                        output_str += str(resp) + end

            case "remove_contact" :
                argnum = 1
                contact = await get_contact_from_arg(mc, cmds[1])
                if contact is None:
                    if json_output :
                        output_str += json.dumps({"error" : "contact unknown", "name" : cmds[1]})+end
                    else:
                        output_str += f"Unknown contact {cmds[1]}{end}"
                else:
                    res = await mc.commands.remove_contact(contact)
                    logger.debug(res)
                    if res.type == EventType.ERROR:
                        output_str += f"Error removing contact: {res}{end}"
                    else:
                        if json_output :
                            output_str += json.dumps(res.payload, indent=4)+end
                        del mc.contacts[contact["public_key"]]

            case "recv" | "r" :
                res = await mc.commands.get_msg()
                logger.debug(res)
                output_str += await process_event_message(mc, res, json_output)

            case "sync_msgs" | "sm":
                first = True
                if json_output :
                    output_str += "["
                    endc=""
                else:
                    endc="\n"
                while True:
                    res = await mc.commands.get_msg()
                    logger.debug(res)
                    # stop on event type, not on empty output : a muted msg displays nothing
                    if res is None or res.type in (EventType.NO_MORE_MSGS, EventType.ERROR):
                        output_str += await process_event_message(mc, res, json_output, end=endc)
                        break
                    ret = await process_event_message(mc, res, json_output, end=endc)
                    if ret != "": # nothing for hidden msgs, and no stray json separator
                        if not first and json_output :
                            output_str += ",\n"
                        output_str += ret
                        first = False
                if json_output :
                    output_str += f"]{end}"

            case "infos" | "i" :
                await mc.commands.send_appstart()
                output_str += json.dumps(mc.self_info,indent=4)+end

            case "advert" | "a":
                res = await mc.commands.send_advert()
                logger.debug(res)
                if res.type == EventType.ERROR:
                    output_str += f"Error sending advert: {res}{end}"
                elif json_output :
                    output_str += json.dumps(res.payload, indent=4)+end
                else:
                    output_str += f"Advert sent{end}"

            case "cli":
                argnum = 1
                res = await mc.commands.run_cli_command(cmds[1])
                logger.debug(res)
                if res.type == EventType.ERROR:
                    output_str += f"Error sending cli command: {res}{end}"
                elif json_output:
                    output_str += json.dumps(res.payload) + end
                else:
                    output_str += res.payload['text'] + end

            case "send_raw":
                argnum = 1
                res = await mc.commands.send_raw_packet(cmds[1])
                logger.debug(res)
                if res.type == EventType.ERROR:
                    output_str += f"Error sending raw packet [{cmds[1]}]: {res}{end}"

            case "flood_advert" | "floodadv":
                res = await mc.commands.send_advert(flood=True)
                logger.debug(res)
                if res.type == EventType.ERROR:
                    output_str += f"Error sending advert: {res}{end}"
                elif json_output :
                    output_str += json.dumps(res.payload, indent=4)+end
                else:
                    output_str += f"Advert sent{end}"

            case "sleep" | "s" :
                argnum = 1
                await asyncio.sleep(parse_duration(cmds[1]))

            case "wait_key" | "wk" :
                try :
                    ps = PromptSession()
                    if json_output:
                        await ps.prompt_async()
                    else:
                        with patch_stdout(raw=True):
                            await ps.prompt_async(f"Press Enter to continue ...{end}")
                except (EOFError, KeyboardInterrupt, asyncio.CancelledError):
                    pass

            case "wait_msg" | "wm" :
                ev = await mc.wait_for_event(EventType.MESSAGES_WAITING)
                if ev is None:
                    output_str += f"Timeout waiting msg{end}"
                else:
                    res = await mc.commands.get_msg()
                    logger.debug(res)
                    output_str += await process_event_message(mc, res, json_output)

            case "trywait_msg" | "wmt" :
                argnum = 1
                if await mc.wait_for_event(EventType.MESSAGES_WAITING, timeout=parse_duration(cmds[1])) :
                    res = await mc.commands.get_msg()
                    logger.debug(res)
                    output_str += await process_event_message(mc, res, json_output)

            case "wmt8"|"]":
                if await mc.wait_for_event(EventType.MESSAGES_WAITING, timeout=8) :
                    res = await mc.commands.get_msg()
                    logger.debug(res)
                    output_str += await process_event_message(mc, res, json_output)

            case "wait_ack" | "wa" | "}":
                res = await mc.wait_for_event(EventType.ACK, timeout = 5)
                logger.debug(res)
                if res is None:
                    if json_output :
                        output_str += json.dumps({"error" : "Timeout waiting ack"})+end
                    else:
                        output_str += f"Timeout waiting ack{end}"
                elif json_output :
                    output_str += json.dumps(res.payload, indent=4)+end
                else :
                    output_str += f"Msg acked{end}"

            case "msgs_subscribe" | "ms" :
                await subscribe_to_msgs(mc, json_output=json_output)

            case "mute":
                if len(cmds) < 2: # no arg, list muted
                    await mc.ensure_contacts()
                    await get_channels(mc)
                    muted = []
                    for k in sorted(process_event_message.muted):
                        muted.append({"key" : k, "name" : chat_name(mc, k)})
                    if json_output :
                        output_str += json.dumps(muted)+end
                    elif muted:
                        output_str += "\n".join(f"{m['name']} ({m['key']})" for m in muted) + end
                else:
                    argnum = 1
                    k = await get_chat_key(mc, cmds[1]) if len(cmds) > 1 else None
                    if k is None:
                        logger.error(f"Unknown contact or channel for {cmd}")
                    else:
                        process_event_message.muted.add(k)

            case "unmute":
                if len(cmds) < 2: # no arg, list muted
                    output_str += "Unmuting all contacts" + end
                    process_event_message.muted.clear()
                    output_str += await flush_unread(mc, json_output)
                else:
                    argnum = 1
                    k = await get_chat_key(mc, cmds[1]) if len(cmds) > 1 else None
                    if k is None:
                        logger.error(f"Unknown contact or channel for {cmd}")
                    else:    
                        process_event_message.muted.discard(k)
                        output_str += await flush_unread(mc, json_output)

            case "focus" : # only display msgs from current contact
                if process_event_message.focus and not json_output:
                    output_str += "Already focused" + end
                process_event_message.focus = True

            case "unfocus" : # quit focus mode
                process_event_message.focus = False
                output_str += await flush_unread(mc, json_output)

            case "unread" : # lists hidden contacts/channels with their unread count
                await mc.ensure_contacts()
                await get_channels(mc)
                counts = unread_counts(mc, reload=True) # explicit cmd: resync with files
                if process_event_message.focus:
                    # focus: everything but current is hidden, only list those with msgs
                    keys = [k for k, n in counts.items() if n > 0 and hidden(k)]
                else:
                    keys = sorted(process_event_message.muted | {k for k in counts if hidden(k)})
                entries = [{"key": k, "name": chat_name(mc, k), "unread": counts.get(k, 0)} for k in keys]
                entries.sort(key=lambda e: (-e["unread"], e["name"].lower()))
                if json_output:
                    output_str += json.dumps({"focus": process_event_message.focus,
                                              "unread": entries}) + end
                else:
                    if not entries:
                        if process_event_message.focus:
                            lines = ["Focus mode"]
                            lines += [" No unread messages"]
                        else:
                            lines = ["No muted recipient"]
                    else:
                        lines = ["Focus mode" if process_event_message.focus else "Muted recipients"]
                        lines += [f" {e['name']} ({e['key']}): {e['unread']}" for e in entries]
                    output_str += "\n".join(lines) + end # end only after the last line

            case "echo" : # prints arg to output, for debug purposes mainly
                argnum = 1
                output_str += cmds[1] + end

            case "script" :
                if len(cmds) > 1:
                    argnum = 1
                    file_name = cmds[1]
                else:
                    file_name = await prompt_for_file()
                if not file_name is None:
                    file_name = os.path.expanduser(file_name)
                    output_str += await process_script(mc, file_name, json_output=json_output, sink=sink)

            case "alias":
                if len(cmds) > 2:
                    argnum = 2
                    if cmds[2] == "":
                        ALIASES.pop(cmds[1], None)
                    elif TOKEN_RE.search(raw[2]):
                        logger.error("Cannot define an alias from an external value")
                    elif not cmds[1][:1].isalnum():
                        logger.error("Alias key must start with a letter or digit")
                    else:
                        ALIASES[cmds[1]] = cmds[2]
                elif len(cmds) > 1: # get value if exists
                    argnum = 1
                    if not cmds[1] in ALIASES:
                        logger.error("Alias not set")
                    else:
                        output_str += ALIASES[cmds[1]] + end
                else: # no arg ... synonym of aliases
                    output_str += json.dumps(ALIASES, indent=4) + end

            case "aliases":
                output_str += json.dumps(ALIASES, indent=4) + end

            case "aliases_load":
                if len(cmds) > 1:
                    argnum = 1
                    file_name = cmds[1]
                else:
                    file_name = await prompt_for_file()

                if not file_name is None:
                    file_name = file_name.strip()
                    fn = file_name
                    file_name = os.path.expanduser(file_name)
                    if not os.path.exists(file_name) :
                        if os.path.exists(MCCLI_CONFIG_DIR + file_name) :
                            file_name = MCCLI_CONFIG_DIR + file_name
                        else:
                            logger.error(f"File not found {fn}")
                            file_name = None
                    if not file_name is None:
                        with open(file_name, "r") as f:
                            na = json.load(f)
                            if isinstance (na, dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in na.items()):
                                ALIASES.update(na)
                            else:
                                logger.error("Malformed aliases file")

            case "handler_attach":
                argnum = 2
                htype = cmds[1]
                cmd = cmds[2]
                process = None

                try:
                    if not htype in ["msgs", "rxlog", "chan_data", "telemetry"]:
                        raise ValueError (f"Unknown handler type {htype}")
                    process = await asyncio.create_subprocess_exec(
                        *program_args(raw[2]),
                        stdin=asyncio.subprocess.PIPE,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.STDOUT,
                    )
                    handler = {}
                    LAST_HANDLER_ID = LAST_HANDLER_ID + 1
                    handler["id"] = LAST_HANDLER_ID
                    handler["type"] = htype
                    handler["cmd"] = cmd
                    handler["process"] = process
                    handler["queue"] = asyncio.Queue(maxsize=HANDLER_QUEUE_SIZE)
                    handler["closed"] = False
                    handler["writer_task"] = asyncio.create_task(write_handler(handler))
                    handler["output_task"] = asyncio.create_task(
                        relay_handler_output(handler))
                    HANDLERS[htype][LAST_HANDLER_ID] = handler
                    if json_output:
                        output_str += json.dumps(handler, default=str)+end
                    else:
                        output_str += f"New handler {handler['id']}{end}"
                except ValueError as e:
                    logger.error(f"Value error {e}")
                except FileNotFoundError:
                    logger.error(f"File not found {cmd}")
                except PermissionError:
                    logger.error(f"Permission denied: {cmd}")
                except OSError as e:
                    logger.error(f"Cannot pipe: {e}")
                except BrokenPipeError:
                    logger.error(f"Broken pipe")

            case "handler_detach":
                argnum = 1
                nb = int(cmds[1])
                handlers = HANDLERS["msgs"]|HANDLERS["rxlog"]|HANDLERS["chan_data"]|HANDLERS["telemetry"]
                handler = handlers[nb]
                handler["closed"] = True
                for task_name in ("writer_task", "output_task"):
                    handler[task_name].cancel()
                for task_name in ("writer_task", "output_task"):
                    try:
                        await handler[task_name]
                    except asyncio.CancelledError:
                        pass
                handler["process"].stdin.close()
                try:
                    await asyncio.wait_for(handler["process"].wait(), timeout=5)
                except asyncio.TimeoutError:
                    handler["process"].terminate()
                    try:
                        await asyncio.wait_for(handler["process"].wait(), timeout=5)
                    except asyncio.TimeoutError:
                        handler["process"].kill()
                        await handler["process"].wait()
                det = HANDLERS[handler["type"]].pop(nb)
                if json_output:
                    output_str += json.dumps({"handler": det,
                                              "status": "detatched"}, default=str)+end
                else:
                    output_str += f"Successfully detached {nb} of cmd {handler['cmd']}{end}"

            case "handlers":
                output_str += json.dumps(HANDLERS, default=str)+end

            case "timer":
                argnum = 2 # [-j] [-x] [-n<count>] [-c<contact>] [-s<scope>] [-u] [-f] secs line
                t_contact = None
                t_scope = set_scope.current_scope
                if t_scope is None:
                    t_scope = ""
                t_json = json_output
                t_count = None # None = runs until cancelled
                t_exec = False # -x : first run without delay
                t_stream = False # -u : unbuffered, pipe output goes under the prompt
                t_fin = False # -f : tell when the timer has finished (with -n)
                valid = True

                args = cmds[1:]
                while len(args) > 0 and args[0][0] == "-":
                    argnum += 1

                    if args[0].startswith("-x"): # exec now, then every s seconds
                        t_exec = True

                    if args[0].startswith("-n"): # number of runs before disarming
                        if args[0][2:].isdigit() and int(args[0][2:]) > 0:
                            t_count = int(args[0][2:])
                        else:
                            valid = False
                            logger.error(f"Invalid count {args[0][2:]!r} for -n, expected a positive integer")

                    if args[0].startswith("-j"): # force json output for the timer
                        t_json = True

                    if args[0].startswith("-c"): # contact (~ for root)
                        c = args[0][2:]
                        if c == "~" or c == "/":
                            t_contact = None
                        else:
                            t_contact = await get_contact_from_arg(mc, c)
                            if t_contact is None:
                                if is_ambiguous(mc, c):
                                    valid = False
                                elif c == "public":
                                    t_contact = {"adv_name" : "public", "type" : 0, "chan_nb" : 0}
                                    if hasattr(mc, "channels"):
                                        t_contact["adv_name"] = mc.channels[0]["channel_name"]
                                elif c.startswith("ch") and c[2:].isnumeric():
                                    nb = int(c[2:])
                                    t_contact = {"adv_name" : c, "type" : 0, "chan_nb" : nb}
                                    if hasattr(mc, "channels"):
                                        t_contact["adv_name"] = mc.channels[nb]["channel_name"]
                                else:
                                    chan = await get_channel_by_name(mc, c)
                                    if chan is None:
                                        valid = False
                                        logger.error(f"Unknown contact {c}")
                                    else:
                                        t_contact = {"adv_name": chan["channel_name"],
                                                     "type": 0,
                                                     "chan_nb": chan["channel_idx"],}

                    if args[0].startswith("-u"): # unbuffered: streaming
                        t_stream = True

                    if args[0].startswith("-f"): # inform when the timer finishes
                        t_fin = True

                    if args[0].startswith("-s"): # scope
                        t_scope = args[0][2:]

                    args = args[1:]

                if valid:
                    LAST_TIMER_ID = LAST_TIMER_ID + 1
                    timer = {}
                    timer["id"] = LAST_TIMER_ID
                    timer["secs"] = parse_duration(args[0])
                    timer["cmd"] = raw[argnum]
                    timer["scope"] = t_scope
                    timer["contact"] = t_contact
                    timer["json"] = t_json
                    timer["exec"] = t_exec
                    timer["stream"] = t_stream
                    timer["fin"] = t_fin
                    timer["count"] = t_count
                    timer["remaining"] = t_count
                    timer["task"] = asyncio.create_task(run_timer(mc, timer))
                    TIMERS[LAST_TIMER_ID] = timer
                    if json_output:
                        output_str += json.dumps(timer, default=str)+end
                    else:
                        output_str += f"New timer {timer['id']}{end}"

            case "timer_cancel":
                argnum = 1
                nb = int(cmds[1])
                timer = TIMERS.pop(nb, None)
                if timer is None:
                    logger.error(f"No timer {nb} (unknown, cancelled or already finished)")
                    return (raw[argnum+1:], output_str)
                timer["task"].cancel()
                try:
                    await timer["task"]
                except asyncio.CancelledError:
                    pass
                if json_output:
                    output_str += json.dumps({"timer": timer, "status": "cancelled"}, default=str)+end
                else:
                    output_str += f"Cancelled timer {nb} of cmd {timer['cmd']}{end}"

            case "timers":
                shown = {k: {**t, "cmd": expand(t["cmd"])} for k, t in TIMERS.items()}
                output_str += json.dumps(shown, default=str)+end

            case "chat" | "im" | "interactive":
                # kept for retrocompatibility, but this is now not 
                # allowed to do chat from chat so this will break the loop
                pass

            case _ :
                logger.debug(f"Unknown command : {cmd}, {cmds} not executed ...")
                return (None, output_str)

        logger.debug(f"cmd {cmds[0:argnum+1]} processed ...")
        return (raw[argnum+1:], output_str)

    except IndexError:
        logger.error("Error in parameters")
        return ([], "")
    except (EOFError, KeyboardInterrupt):
        logger.error("Cancelled")
        return ([], "")
    except Exception as e:
        logger.error(f"Unexpected error while processing '{cmds[0]}': {e}")
        logger.debug(traceback.format_exc())
        return ([], "")

async def process_cmds (mc, cmds, json_output=False, sink=sys.stdout, end="\n") :
    while cmds and len(cmds) > 0 :
        (cmds, cur_output) = await next_cmd(mc, cmds, json_output, sink=sink, end=end)
        if not cur_output is None:
            sink.write(cur_output)
            sink.flush()
        if cmds is None:
            return False
    return True

async def process_script(mc, file, json_output=False, sink=sys.stdout):
    output_str = ""

    file = file.strip()
    if not os.path.exists(file) :
        if os.path.exists(MCCLI_CONFIG_DIR + file) :
            file = MCCLI_CONFIG_DIR + file
        else:
            logger.info(f"file {file} not found")
            if json_output :
                output_str += json.dumps({"error" : f"file {file} not found"})+"\n"
            return output_str

    with open(file, "r") as f :
        lines=f.readlines()

    for line in lines:
        line = line.strip()
        if not (line == "" or line[0] == "#"):
            logger.debug(f"processing {line}")
            try :
                cmds = shlex.split(line, posix=True)
                res = await process_cmds(mc, cmds, json_output=json_output, sink=sink)
                if not res:
                    logger.error(f"Problem executing {cmds}")
            except ValueError:
                logger.error(f"Error processing {line}")
    return output_str

def version():
    print (f"meshcore-cli: command line interface to MeshCore companion radios {VERSION}")

def command_help():
    print("""    ?<cmd> may give you some more help about cmd
  General commands
    script <filename>      : execute commands in filename
    infos                  : print informations about the node      i
    self_telemetry         : print own telemtry                     t
    card                   : export this node URI                   e
    ver                    : firmware version                       v
    reboot                 : reboots node
    sleep <secs>           : sleeps for a given amount of secs      s
    wait_key               : wait until user presses <Enter>        wk
    apply_to <f> <cmds>    : sends cmds to contacts matching f      at
    alias <key> <cmd>      : create an alias for key, see ?alias
    aliases                : list all aliases
    aliases_load           : load aliases from a file
    handler_attach <d> <c> : attach c as a handler for d
    handler_detach <n>     : detach an handler (from its handle n)
    timer [-x] [-n<k>] <s> <c> : runs command c every s seconds (k times if -n, now if -x)
    timer_cancel <n>       : cancels a timer (from its handle n)
    timers                 : lists current timers
  Messaging
    msg <name> <msg>       : send message to node by name           m  {
    wait_ack               : wait an ack                            wa }
    chan <nb> <msg>        : send message to channel number <nb>    ch
    public <msg>           : send message to public channel (0)     dch
    recv                   : reads next msg                         r
    wait_msg               : wait for a message and read it         wm
    sync_msgs              : gets all unread msgs from the node     sm
    msgs_subscribe         : display msgs as they arrive            ms
    mute [contact|chan]    : hide its msgs, kept until unmute or "to"
                             without arg, lists muted contacts/channels
    unmute [contact|chan]  : display kept msgs and stop muting
                             without arg, unmutes all
    focus                  : only show msgs of current contact
    unfocus                : show msgs for all unmuted contacts
    unread                 : gets unread message number for muted ct
    get_channels           : prints all channel info
    get_channel <n>        : get info for channel (by number or name)
    set_channel n nm [k]   : set channel info (nb, name, key)
    add_channel name [key] : add new channel with optional key
    remove_channel <n>     : remove channel (by number or name)
    scope <s>              : sets scope for flood messages
  Management
    advert                 : sends advert                           a
    floodadv               : flood advert
    get <param>            : gets a param, \"get help\" for more
    set <param> <value>    : sets a param, \"set help\" for more
    time <epoch>           : sets time to given epoch
    clock                  : get current time
    clock sync             : sync device clock                      st
    node_discover <filter> : discovers nodes based on their type    nd
    cli <cmd>              : executes cli command cmd
    send_raw <pkt>         : sends a raw packet (hex string)
  Contacts
    contacts / list        : gets contact list                      lc
    reload_contacts        : force reloading all contacts           rc
    contact_info <ct>      : prints information for contact ct      ci
    contact_timeout <ct> v : sets temp default timeout for contact
    share_contact <ct>     : share a contact with others            sc
    export_contact <ct>    : get a contact's URI                    ec
    import_contact <URI>   : import a contact from its URI          ic
    remove_contact <ct>    : removes a contact from this node
    add_contact <k> <t> <n>: adds contact: key type name
    path <ct>              : diplays path for a contact
    disc_path <ct>         : discover new path and display          dp
    reset_path <ct>        : resets path to a contact to flood      rp
    change_path <ct> <pth> : change the path to a contact           cp
    advert_path <key>      : get path from advert                   ap
    change_flags <ct> <f>  : change contact flags (tel_l|tel_a|star)cf
    req_acl <ct>           : requests access control list for node  ra
    req_telemetry <ct>     : prints telemetry data as json          rt
    sub_telemetry c d md   : subscribe to pushed telemetry
    unsub_telemetry c      : unsubscribe to pushed telemetry
    req_regions <ct>       : prints regions from repeater           rr
    req_owner <ct>         : prints owner for a repeater            ro
    req_owner_info <ct>    : prints firmware, name, owner (login)   roi
    req_clock <ct>         : prints repeater timestamp (for sync)
    req_mma <ct>           : requests min/max/avg for a sensor      rm
    pending_contacts       : show pending contacts
    add_pending <pending>  : manually add pending contact
    flush_pending          : flush pending contact list
  Repeaters
    login <name> <pwd>     : log into a node (rep) with given pwd   l
    logout <name>          : log out of a repeater
    cmd <name> <cmd>       : sends a command to a repeater (no ack) c  [
    wmt8                   : wait for a msg (reply) with a timeout     ]
    req_status <name>      : requests status from a node            rs
    req_neighbours <name>  : requests for neighbours in binary form rn
    node_discover          : lauch a local node discovery
    add_discovered <key>   : add a discovered node (repeater) to the list
    trace <path>           : run a trace, path is comma separated""")

def usage () :
    """ Prints some help """
    version()
    command_usage()
    print(" Available Commands and shorcuts (can be chained) :""")
    command_help()

def command_usage() :
    print("""
   Usage : meshcore-cli <args> <commands>

 Arguments :
    -h : prints help for arguments and commands
    -v : prints version
    -i : force interactive loop after executing commands
    -j : json output (disables init file)
    -D : debug (sets logging to DEBUG)
    -q : quiet (sets logging to ERROR)
    -S : scan for devices and show a selector
    -l : list available ble/tcp (mDNS)/serial devices and exit
    -T <timeout>    : timeout for the ble/mDNS scan (-S and -l) default 2s
    -a <address>    : specifies device address (can be a name)
    -d <name>       : filter meshcore devices with name or address
    -P              : forces pairing via the OS
    --pin <pin>     : forces pairing via the OS using this pin
    -t <hostname>   : connects via tcp/ip
    -p <port>       : specifies tcp port (default 5000)
    -s <port>[:opts]: use serial port <port>
                        opts are comma separated options
                            rts=, dtr=, baud=
    -b <baudrate>   : specify baudrate
    -C              : toggles classic mode for prompt
    -c <on/off>     : disables most of color output if off
    -r              : repeater mode (raw text CLI, use with -s)
""")

def get_help_for (cmdname, context="line") :
    if cmdname == "apply_to" or cmdname == "at" :
        print("""apply_to <f> <cmd> : applies cmd to contacts matching filter <f>
    Filter is constructed with comma separated fields :
     - u, matches modification time < or > than a timestamp
            (can also be days hours or minutes ago if followed by d,h or m)
     - a, same as u but for advert time
     - t, matches the type (1: client, 2: repeater, 3: room, 4: sensor)
     - h, matches number of hops
     - d, direct, similar to h>-1
     - f, flood, similar to h<0 or h=-1
     - b, show nodes that have all specified flag bits on (bit 0 is favourite)

    Note: Some commands like contact_name (aka cn), contact_key (aka ck), contact_type (aka ct), reset_path (aka rp), forget_password (aka fp) can be chained. There is also a sleep command taking an optional event. The sleep will be issued after the command, it helps limiting rate through repeaters ...

    Examples:
        # removes all clients that have not been updated in last 2 days
        at u<2d,t=1 remove_contact
        # gives traces to repeaters that have been updated in the last 24h and are direct
        at t=2,u>1d,d cn trace
        # tries to do flood login to all repeaters
        at t=2 rp login
""")

    elif cmdname == "node_discover" or cmdname == "nd" or cmdname == "list_discovered" or cmdname == "add_discovered" :
        print("""node_discover [-t<filter>] [-f] : discovers 0-hop nodes and displays signal info

    `-t` asks for nodes regarding filter.
    filter can be an integer value or "all" for all types or nodes or a comma separated list consisting of :
     - cli or comp for companions
     - rep for repeaters
     - sens for sensors
     - room for chat rooms

    `-f` or `-full`: will ask for the full key of the node
    
    BEWARE: filter option have changed since v1.6.4, using -t is now mandatory !!!

    Once node_discover has been performed with -f (to get full key) you can add the node using `add_discovered` or list them with `list_discovered`. The discovered list is emptied at each node discovery.

add_discovered [-n<name>] [-a] <pubkey_prefix>

    `-n`: to give a name to the node
    `-a`: will add all found nodes (won't use the provided name though)
    <pubkey_prefix>: to identify the node to add if `-a` has not been used

""")

    elif cmdname == "get" :
        print("""Gets parameters from node
  Please see also help for set command, which is more up to date ...
    name               : node name
    bat                : battery level in mV
    fstats             : fs statistics
    coords             : adv coordinates
    lat                : latitude
    lon                : longitude
    radio              : radio parameters
    tx                 : tx power
    private_key        : private key of the node
    print_snr          : snr display in messages
    focus              : focus mode (on/off)
    print_adverts      : display adverts as they come
    print_new_contacts : display new pending contacts when available
    print_path_updates : display path updates as they come
    custom             : all custom variables in json format
                each custom var can also be get/set directly
    stats/status       : print status of the node
    stats_core         : core stats (bat/error/uptime/queue)
    stats_radio        : radio stats (noise/rssi/snr/tx_air/rx_air)
    stats_packets      : packets stats (recv/sent/flood/direct)
    allowed_repeat_freq: possible frequency ranges for repeater mode
    path_hash_mode
""")

    elif cmdname == "set" :
        print("""Available parameters :
  device:
    pin <pin>                   : ble pin
    radio <freq,bw,sf,cr>       : radio params
    tuning <rx_dly,af>          : tuning params
    tx <dbm>                    : tx power
    name <name>                 : node name
    lat <lat>                   : latitude
    lon <lon>                   : longitude
    private_key                 : private key
    coords <lat,lon>            : coordinates
    multi_ack <on/off>          : multi-acks feature
    telemetry_mode_base <mode>  : set basic telemetry mode all/selected/off
    telemetry_mode_loc <mode>   : set location telemetry mode all/selected/off
    telemetry_mode_env <mode>   : set env telemetry mode all/selected/off
    advert_loc_policy <policy>  : "share" means loc will be shared in adv
    manual_add_contacts <on/off>: let user manually add contacts to device
      - when off device automatically adds contacts from adverts
      - when on contacts must be added manually using add_pending
        (pending contacts list is built by meshcli from adverts while connected)
    autoadd_config              : set autoadd_config flags (see ?autoadd)
    path_hash_mode <value>
  display:
    print_timestamp <on/off/fmt>: toggle printing of timestamp, can be strftime format
    print_snr <on/off>          : toggle snr display in messages
    focus <on/off/1/0/toggle>   : only show msgs of current contact
    print_adverts <on/off>      : display adverts as they come
    print_new_contacts <on/off> : display new pending contacts when available
    print_path_updates <on/off> : display path updates as they come
    json_log_rx <on/off>        : logs packets incoming to device as json
    channel_echoes <on/off>     : print repeats for channel data
    advert_echoes <on/off>      : print repeats for adverts
    echo_unk_chans <on/off>     : also dump unk channels (encrypted)
    color <on/off>              : color off should remove ANSI codes from output
  meshcore-cli behaviour:
    classic_prompt <on/off>     : activates less fancier prompt
    arrow_head <string>         : change arrow head in prompt
    slash_start <string>        : idem for slash start
    slash_end <string>          : slash end
    invert_slash <on/off>       : apply color inversion to slash
    auto_update_contacts <on/of>: auto sync contact list with device
""")

    elif cmdname == "scope":
        print("""scope <scope> : changes flood scope of the node

    The scope command can be used from command line or interactive mode to set the region in which flood packets will be transmitted.

Managing Flood Scope in interactive mode
    Flood scope has recently been introduced in meshcore (from v1.10.0). It limits the scope of packets to regions, using transport codes in the frame.
    When entering chat mode, scope will be at default_scope.
    You can switch scope using the scope command, or postfixing the to command with %<scope>.
    Scope can also be applied to a command using % before the scope name. For instance login%#Morbihan will limit diffusion of the login command (which is usually sent flood to get the path to a repeater) to the #Morbihan region.

    Default_scope for the device can be set/get by using set default_scope and get default_scope, if set, the scope will revert to this default.

    When default_scope is active, there is no scope showed on the prompt/

    Setting scope to "0" goes back to default scope. Setting scope to "*" forces messages to be sent unscoped.
""")

    elif cmdname == "contact_info":
        print("""contact_info <ct> : displays contact info

    in interactive mode, there are some lighter commands that can be chained to give more compact information
        - contact_name (cn)
        - contact_key (ck)
        - contact_type (ct)
""")

    elif cmdname == "pending_contacts" or cmdname == "flush_pending" or cmdname == "add_pending" or cmdname == "autoadd" or cmdname == "add_contact":
        print("""Contact management

To receive a message from another user, it is necessary to have its public key. This key is stored on a contact list in the device, and this list has a finite size (50 when meshcore started, now over 350 for most devices).

By default contacts are automatically added to the device contact list when an advertisement is received, so as soon as you receive an advert, you can talk with your buddy.

With growing number of users, it becomes necessary to manage contact list and one of the ways is to add contacts manually to the device. This is done by turning on manual_add_contacts. Once this option has been turned on, a pending list is built by meshcore-cli from the received adverts. You can view the list issuing a pending_contacts command, flush the list using flush_pending or add a contact from the list with add_pending followed by the key of the contact or its name (both will be auto-completed with tab).

This feature only really works in interactive mode.

You can also set autoadd_config flag to filter contacts that are automatically added to your contact list (this will work when manual_add_contact is set to True).

// Auto-add config bitmask
// Bit 0: If set, overwrite oldest non-favourite contact when contacts file is full
// Bits 1-4: these indicate which contact types to auto-add when manual_contact_mode = 0x01
#define AUTO_ADD_OVERWRITE_OLDEST (1 << 0)  // 0x01 - overwrite oldest non-favourite when full
#define AUTO_ADD_CHAT             (1 << 1)  // 0x02 - auto-add Chat (Companion) (ADV_TYPE_CHAT)
#define AUTO_ADD_REPEATER         (1 << 2)  // 0x04 - auto-add Repeater (ADV_TYPE_REPEATER)
#define AUTO_ADD_ROOM_SERVER      (1 << 3)  // 0x08 - auto-add Room Server (ADV_TYPE_ROOM)
#define AUTO_ADD_SENSOR           (1 << 4)  // 0x10 - auto-add Sensor (ADV_TYPE_SENSOR)

Instead of an int you can use can make a string containing keys which can be (ov, cli, rep, room or sen), parser will look for keys in the string.

Contacts can also be added manually by using `add_contact` command, which takes key, type and name as parameters.

Note: There is also an auto_update_contacts setting that has nothing to do with adding contacts, it permits to automatically sync contact lists between device and meshcore-cli (when there is an update in name, location or path).
""")

    elif "channel" in cmdname:
        print("""Channel management

Channels are used to send messages to a group of people. This group of people share a common key, used to encrypt, identify and decrypt the messages that are sent flood over the network (possibly with a scope).

    Channel commands are the following:
        - get_channels
        - get_channel chan
        - add_channel name [key]
        - set_channel chan name [key]
        - remove_channel chan

There is a fixed number of slots on companions to store channel messages, each channel has a number, a name and a key, the get_channels command lists theses slots.

You can also call get_channel (with number or name) to get information about one channel.

Adding a channel can be done using the set_channel command, taking as parameters the channel number, the name and the key. Key is optional, if not provided, it will be computed from the name.
 The add_channel command won't take a number as it will use first available slot.

There is a special case for auto channels, which starts with a #, these have always their key computed from the name (note that mccli does not lowercase and strip characters so you should be carefull when sharing when users of the android app or ripple).

To remove a channel, use remove_channel, either with channel name or number.
""")

    elif cmdname == "trace" or cmdname == "tr" :
        print("""Trace

Trace is a command used to get signal information (SNR) along a path.

Basic call to trace takes the path to follow as an argument, specifying each repeater along the path with its hash (separated or not with a comma).

Example:

Track-R|*> trace 6a61
 →13.25→[6a]→12.50→[61]→13.50→

At the begining hashes were only 1 byte long. But with firmware after 1.12 you can use multi byte paths (2 bytes long and 4 bytes long hashes). The flag specifying the size of the hashes will either be guessed from the size of the tokens when used with commas, or specified using a colon (0: 1 byte, 1: 2 bytes, 3: 4 bytes), so AAAA,BBBB or AAAABBBB:1 are equivalent. When there is only one repeater on the path, you can put a comma at the end of the path to get the hash size right.

Here are some examples :

Track-R|*> trace 6a,61
 →13.25→[6a]→12.50→[61]→13.50→
Track-R|*> trace 6a61:0
 →13.25→[6a]→12.50→[61]→13.50→
Track-R|*> trace 6a83,6144
 →11.75→[6a83]→12.25→[6144]→13.00→
Track-R|*> trace 6a836144:1
 →12.00→[6a83]→12.00→[6144]→13.75→
Track-R|*> trace 6a83,
 →13.25→[6a83]→13.50→
Track-R|*> trace 6a83:1
 →12.75→[6a83]→12.50→
Track-R|*>

You can also send a trace with a node as parameter, it will (if path to that node is set) use the outgoing path for outgoing and incoming path. If destination is a repeater the trace will be done to the destination, or else to the last repeater of the path.

Track-R/SDQ_FdL_Rep|6a83> trace
 →12.25→[6a83]→12.00→[6144]→12.00→[6a83]→12.00→

In this case, the repeater had a path configured with 2 bytes hash, so it did a two bytes trace, going to the repeater and then coming back.

See also ?path

""")

    elif "path" in cmdname :
        print("""path management (reset_path, change_path)

In Meshcore, there are two ways for a packet to reach a destination, flood or path. Flood messages are send through the mesh and will be repeated once by each repeater along the way (building a path in the packet, so the destination knows where the packet came from). Path message have a path encoded in them, each repeater along the way will repeat the packet and remove its own hash from the path (once at the destination, path is empty).

The path for each contact is stored in the contact information, along with the path len and the path_hash_mode (specifying if its hash is 1, 2 or 3 bytes long. 0 for 1, 1 for 2 and 2 for 3).  A path len of 255 (or -1 if signed) means path is not set (flood).

meshcore-cli provides some functions to manage path :
 * path         : print path to a node
 * reset_path   : set path back to flood
 * change_path  : specify path to destination
 * contact_info : get all information for a contact
 * advert_path  : path taken by an advert
 * disc_path    : discover in and out path for a contact

When using change_path, you specify manually the path to the contact. Path is given as an hex string containing hashes for all repeaters in the way (you can use commas to separate hashes). By default hash_size will be the one of the node. If using commas, it will be guessed from first hash. You can also use a colon to specify path_hash_mode.

If you want to set the path for a node through 112233 445566 778899, you can use
 - 114477:0 or 11,44,77 for one byte hash
 - 112244557788:1 or 1122,4455,7788 for two byte hash
 - 112233445566778899:2 or 112233,445566,778899 for three byte hash

To set an empty path use 0.

To get the path for a contact, you can use three commands:
 - path will gives you the path stored in the node.
 - You can also get a path from a key using advert_path which will give you the path taken for last advert from that node to come.
 disc_path will send a path request and give you input and output path for a node.

Note that the path shown on the prompt only uses 1 byte notation without commas to keep it slim.

""")

    elif "alias" in cmdname or cmdname == "@":
        print("""alias mechanism (alias, aliases, aliases_load, @)

Meshcore-cli lets you create aliases to store a complex line for later use.

Aliases are created using the `alias` command and retreived starting a line with `@` (@ stands for alias recall). `alias <key> \"\"` removes key from aliases, if only one parameter is given to the command, the content of the alias is displayed.

The alias command takes two parameters, alias name and value. Value can contain placeholders, {c} is replaced by contact name if currently in a contact on by first parameter, other parameters are stored into {1} {2} ...

You can list all aliases using `aliases` command and so using `.> <filename> aliases` will save the alias dict in a file (`alias` with no parameter will act as `aliases`).

To recall an alias dict from a file use `aliases_load`, with a name it will try to load aliases from a file by the given name (searching also in mccli config dir), with no name it will prompt you for a file (with a file completer).
""")

    elif cmdname=="lc" or cmdname=="contacts" or cmdname=="list" :
        print("""lc: displays contact list from the the node

lc supports four parameters:
  sort order    : -s
  output format : -f
  filter by type: -t
  filter by flag: -b

Sort order is given as a string with different criterias (lowercase for ascending, uppercase for descending order):
    n: sorts by name
    t: sorts by type
    a: sorts by last advert
    m: sorts by modification time
    h: sorts by path len
    d: sorts by distance
    f: starts with favorites
If several criteria are used, they are evaluated from right to left, so the leftmost one has more priority `-stfn` first sorts by name, then puts the favorites first and finally orders by type.
Use get/set lc_sort_order to get or set default value

Output format is given as a string with one character by field. Name is always displayed first but you can tailor the rest of the output:
    t: type
    k: key prefix
    a: last advert
    m: last modification
    h: hop count
    d: distance (in km)
    b: flag bits (as hex)
Use get/set lc_output_format to get or set default value
""")

    elif "telemetry" in cmdname :
        print("""req_telemetry/sub_telemetry/unsub_telemetry: telemetry management in meshcore-cli

There are two ways to deal with telemetry in meshcore:

Pulled telemetry is the historical way. In meshcore-cli this is done by issuing a `req_telemetry` command on a contact. A json structure obtained from lpp encoded value will be returned if you have the rights to access telemetry.

There is also a pushed telemetry way. You have to subscribe to the node for getting the data, which will be pushed to you whenever a change is noticed.

 In meshcore-cli, to subscribe for telemetry you have to issue a `sub_telemetry` command. This commands has three arguments: the contact, the duration of the registration (in seconds by default but can be specified by appending m or h) and the min_deltas structure, which describes the triggers for telemety push. Min_delta can be sent as a json_encoding structure (same as the one issued by req_telemetry) or a compact structure, where each sensor is specified using the chan:lpp_type:delta format (ex: 1:voltage:0.1,1:temperature:0.5 will look for .1 variation in voltage and .5 variation in temperature from channel 1).

 Once you are subscribed, handlers mechanisms can be used to print the value using your own filters. You can subscribe to the telemetry handler by using `handler_attach telemetry <command>`.

 To unsubscribe to pushed telemetry call `unsub_telemetry

""")

    elif "handler" in cmdname :
        print("""handler_attach/handler_detach/handlers: special handling for incoming data

meshcore-cli lets you attach shell process to msg rx_log chan_data or telemetry

 * `handler_attach <d> <c>` attaches command `c` to the handler `d` (which can be msgs, rxlog, chan_data or telemetry). It returns an handle number.

 * `handler_detach <n>` detaches handler with number `n`
 * `handlers` lists current handlers
""")

    elif "timer" in cmdname:
        print("""timer [-j] [-x] [-n<count>] [-c<contact>] [-s<scope>] [-u] [-f] <s> <line>: runs line every s seconds (s can be postfixed with s, m, h or d)
        
 * args:
  - `-j` forces json output for the timed line.
  - `-x` executes the line immediately, then every `s` seconds (without it, the first run happens after `s` seconds).
  - `-n` runs the line `count` times, then disarms the timer (default: runs until cancelled).
  - `-c` sets the contact the line is run from (`~` for root).
  - `-s` sets the scope for the line, defaults to the current scope.
  - `-u` will execute the command unbuffered in case of redirection (buffering is necessary to easily print output above prompt).
  - `-f` prints a message when the timer has finished.
 * `timer_cancel <n>` cancels timer number `n`
 * `timers` lists current timers
  
 * Note: 
  - The line has to be quoted if it has more than one word, redirections can be used inside the quotes.

""")

    else:
        print(f"Sorry, no help yet for {cmdname}")

# Repeater mode history file
MCCLI_REPEATER_HISTORY_FILE = MCCLI_CONFIG_DIR + "repeater_history"
MCCLI_REGION_FILES_HISTORY = MCCLI_CONFIG_DIR + "region_files_history"

# Repeater command completion dictionary
REPEATER_COMMANDS = {
    "ver": None,
    "board": None,
    "reboot": None,
    "advert": None,
    "clock": {"sync": None},
    "time": None,
    "neighbors": None,
    "neighbor.remove": None,
    "discover.neighbors": None,
    "stats-core": None,
    "stats-radio": None,
    "stats-packets": None,
    "clear": {"stats": None},
    "log": {"start": None, "stop": None, "erase": None},
    "get": {
        "name": None, "radio": None, "tx": None, "freq": None,
        "public.key": None, "prv.key": None, "repeat": None, "role": None,
        "lat": None, "lon": None, "af": None,
        "rxdelay": None, "txdelay": None, "direct.txdelay": None,
        "flood.max": None, "flood.advert.interval": None,
        "advert.interval": None, "guest.password": None,
        "allow.read.only": None, "multi.acks": None,
        "int.thresh": None, "agc.reset.interval": None,
        "bridge.enabled": None, "bridge.delay": None,
        "bridge.source": None, "bridge.baud": None,
        "bridge.channel": None, "bridge.secret": None, "bridge.type": None,
        "adc.multiplier": None, "acl": None,
        "owner.info": None,
    },
    "set": {
        "name": None, "radio": None, "tx": None, "freq": None,
        "prv.key": None, "repeat": {"on": None, "off": None},
        "lat": None, "lon": None, "af": None,
        "rxdelay": None, "txdelay": None, "direct.txdelay": None,
        "flood.max": None, "flood.advert.interval": None,
        "advert.interval": None, "guest.password": None,
        "allow.read.only": {"on": None, "off": None},
        "multi.acks": None, "int.thresh": None, "agc.reset.interval": None,
        "bridge.enabled": {"on": None, "off": None},
        "bridge.delay": None, "bridge.source": None,
        "bridge.baud": None, "bridge.channel": None, "bridge.secret": None,
        "adc.multiplier": None,
        "owner.info": None,
    },
    "powersaving": {"on":None, "off":None,},
    "password": None,
    "erase": None,
    "gps": {"on": None, "off": None, "sync": None, "setloc": None, "advert": {"none": None, "share": None, "prefs": None}},
    "sensor": {"list": None, "get": None, "set": None},
    "region": {"get": None, "put": None, "remove": None, "save": None, "load": None, "home": None, "allowf": None, "denyf": None, "upload": None, "download": None},
    "setperm": None,
    "tempradio": None,
    "quit": None,
    "q": None,
    "help": None,
}

REPEATER_HELP = f"""
{ANSI_BCYAN}Repeater CLI Commands:{ANSI_END}

{ANSI_BGREEN}Info:{ANSI_END}
  ver                 - Firmware version
  board               - Board name
  clock               - Show current time

{ANSI_BGREEN}Stats:{ANSI_END}
  stats-core          - Core stats (uptime, battery, queue)
  stats-radio         - Radio stats (RSSI, SNR, noise floor)
  stats-packets       - Packet statistics (sent/recv counts)
  clear stats         - Reset all statistics

{ANSI_BGREEN}Network:{ANSI_END}
  neighbors           - Show neighboring repeaters (zero-hop)
  advert              - Send advertisement now

{ANSI_BGREEN}Logging:{ANSI_END}
  log start           - Enable packet logging
  log stop            - Disable packet logging
  log                 - Dump log file to console
  log erase           - Erase log file

{ANSI_BGREEN}Configuration (get/set):{ANSI_END}
  get name            - Node name
  get radio           - Radio params (freq,bw,sf,cr)
  get tx              - TX power (dBm)
  get repeat          - Repeat mode on/off
  get public.key      - Node public key
  get advert.interval - Advertisement interval (minutes)
  get owner.info      - Owner information

  set name <name>     - Set node name
  set tx <power>      - Set TX power (dBm)
  set repeat on|off   - Enable/disable repeating
  set radio f,bw,sf,cr - Set radio params (reboot to apply)
  set advert.interval <min> - Set advert interval (60-240 min)
  set owner.info <i>  - Set owner information

{ANSI_BGREEN}Region management:{ANSI_END}
  region             - display currently configured regions
  region save        - save current region config to flash
  region download    - download regions config from node to file
  region (up)load      - upload regions config to node from file
  region home        - get/set home region
  region get         - get info (and parent) for a region
  region put         - adds or update a region
  region remove      - remove a region definition
  region allowf      - gives flood permission to a region
  region denyf       - remove flood permission to a region
  region list        - list allowed/denied regions

{ANSI_BGREEN}System:{ANSI_END}
  reboot              - Reboot device
  erase               - Erase filesystem (serial only)
  script <file>       - Execute script

{ANSI_BYELLOW}Type 'quit' or 'q' to exit, Ctrl+C to abort{ANSI_END}
"""

async def prompt_for_file():
    try:
        if os.path.isdir(MCCLI_CONFIG_DIR):
            region_files_history = FileHistory(MCCLI_REGION_FILES_HISTORY)
        else:
            region_files_history = None
    except Exception:
        region_files_history = None

    file_session = PromptSession(
        history=region_files_history,
        wrap_lines=False,
        mouse_support=False,
        complete_style=CompleteStyle.MULTI_COLUMN
    )

    # Setup key bindings
    bindings = KeyBindings()

    @bindings.add("escape")
    def _(event):
        event.app.current_buffer.cancel_completion()

    path_completer = PathCompleter(expanduser=True)

    with patch_stdout(raw=True):
        file_path = await file_session.prompt_async(
            "Enter filename (Tab to complete CTRL+C to cancel): ",
            completer=path_completer,
            complete_while_typing=False,
            key_bindings=bindings
        )

    return file_path

async def process_repeater_script(ser, file):
    if not os.path.exists(file) :
        logger.info(f"file {file} not found")
        return

    with open(file, "r") as f :
        lines=f.readlines()

    for line in lines:
        line = line.strip()
        if not (line == "" or line[0] == "#"):
            logger.debug(f"processing {line}")
            try :
                res = await process_repeater_line(ser, line, echo=True)
                if not res:
                    logger.info("Error during script execution, exiting")
                    break
            except ValueError:
                logger.error(f"Error processing {line}")
                break

async def process_repeater_line(ser, cmd, echo=False, repeater_name=None) :
    if cmd.lower() == "help":
        print(REPEATER_HELP)
        return True

    if cmd.lower() == "clock sync" or cmd.lower() == "st" or cmd.lower() == "sync_time":
        cur_time = int(time.time())
        print(f'{ANSI_GREEN}Syncing clock to'
              f' {datetime.datetime.fromtimestamp(cur_time).strftime("%Y-%m-%d %H:%M:%S")}'
              f' ({cur_time}){ANSI_END}')
        cmd = f"time {cur_time}"

    if cmd.lower().startswith("region upload") or\
            cmd.lower().startswith("region load"): # removing normal load behavior
        try:
            if len(cmd.split(" ")) < 3: # prompt for a filename
                file_path = await prompt_for_file()
            else :
                file_path = cmd.lower().split(" ", 3)[2]

            file_path = os.path.expanduser(file_path)
            with open(file_path, "r") as file:
                ser.write("region load\r".encode())
                for line in file:
                    if line.strip() == "": # terminate on empty line
                        break
                    if not line.startswith(";"): # don't send lines starting with ;
                        ser.write(f"{line.rstrip()}\r".encode())
                ser.write("\r".encode())

        except FileNotFoundError:
            logger.error("File not found")
            return False
        except (EOFError, KeyboardInterrupt):
            logger.info("Region upload canceled")
            return False

        # in any case, send an empty line and clean buffer
        cmd = ""

    if cmd.lower().startswith("region download"):
        try:
            if cmd.lower() == "region download": # prompt for a filename
                file_path = await prompt_for_file()
            else :
                file_path = cmd.lower().split(" ", 3)[2]

            file_path = os.path.expanduser(file_path)

            with open(file_path, "w") as file:
                # write header (name and timestamp)
                if repeater_name is None:
                    repeater_name = await get_repeater_name(ser)

                file.write(f"; Regions spec downloaded from {repeater_name}\n")
                file.write(f"; On {datetime.datetime.fromtimestamp(time.time()).strftime('%a %d %b %Y %H:%M %z')}\n")

                ser.write("region\r".encode()) # send regions command

                # seek start of regions description
                line = ser.readline().decode(errors='ignore')
                i = 0
                while not line.startswith("  ->") :
                    line = ser.readline().decode(errors='ignore')
                    i += 1
                    if i > 30:
                        logger.error("Error while communicating with target for downloading region")
                        return False

                line = line[5:]

                while line.rstrip() != "":
                    file.write(line)
                    line = ser.readline().decode(errors='ignore')

                logger.info(f"{ANSI_CYAN}Wrote regions spec to {file_path}{ANSI_END}")
        except FileNotFoundError:
            logger.error("File not found")
            return False
        except (EOFError, KeyboardInterrupt):
            logger.info("Region download canceled")
            return False

        return True

    if cmd.lower().startswith("script"):
        try:
            if cmd.lower() == "script": # prompt for a filename
                file_path = await prompt_for_file()
            else :
                file_path = cmd.lower().split(" ", 2)[1]

            file_path = os.path.expanduser(file_path)

            return await process_repeater_script(ser, file_path)

        except FileNotFoundError:
            logger.error("File not found")
            return False
        except (EOFError, KeyboardInterrupt):
            logger.info("Script canceled")
            return False

    # Send command with CR terminator
    if cmd != "":
        ser.write(f"{cmd}\r".encode())
    await asyncio.sleep(0.3)

    # Read response
    result = True
    response = strip_controls(ser.read(ser.in_waiting or 4096).decode(errors='ignore'))
    if response:
        # Clean up echo and format response
        lines = response.rstrip().split('\n')
        for line in lines:
            line = line.rstrip()
            if line and (echo or line != cmd):  # Skip echo of command
                # Color code certain responses
                if line.strip().startswith("OK") or line.strip().startswith("ok"):
                    print(f"{ANSI_GREEN}{line}{ANSI_END}")
                elif line.strip().startswith("Error") or line.strip().startswith("ERR"):
                    print(f"{ANSI_RED}{line}{ANSI_END}")
                elif line.strip().startswith("->"):
                    print(f"{ANSI_CYAN}{line}{ANSI_END}")
                elif line.strip().startswith("DEBUG"):
                    pass
                else:
                    print(line)
            if "-> Unknown command" in line or \
                "-> Error" in line :
                result = False
    return result

async def setup_repeater_serial(port, baudrate):
    """Interactive loop for repeater text CLI (raw serial commands)"""
    import serial as pyserial

    logger.info(f"{ANSI_BCYAN}Connecting to repeater at {port} ({baudrate} baud)...{ANSI_END}")
    try:
        ser = pyserial.Serial(port, baudrate, timeout=1)
    except PermissionError:
        print(f"{ANSI_BRED}Error: Permission denied. Try running with sudo or add user to dialout group.{ANSI_END}")
        return None
    except Exception as e:
        print(f"{ANSI_BRED}Error opening serial port: {e}{ANSI_END}")
        return None

    await asyncio.sleep(0.5)  # Wait for connection to stabilize
    ser.reset_input_buffer()

    # Send initial CR to wake up CLI
    ser.write(b"\r")
    await asyncio.sleep(0.2)
    ser.reset_input_buffer()

    return ser

async def get_repeater_name(ser):
    # Try to get device name
    ser.write(b"get name\r")
    line = ""
    i = 0
    while not line.startswith("get name"):
        line = ser.readline().decode(errors="ignore").rstrip()
        i += 1
        if (i>30) :
            logger.error("Could not retreive name")
            return "UNKNOWN"

    device_name = "Repeater"
    line = ser.readline().decode(errors="ignore").rstrip()
    if (line.startswith("  -> > ")):
        device_name = strip_controls(line[7:])

    return device_name

async def get_repeater_version(ser):
    # Getting version
    ser.write(b"ver\r")
    line = ser.readline().decode(errors="ignore").rstrip()
    i = 0
    while not line == "ver":
        line = ser.readline().decode(errors="ignore").rstrip()
        i += 1
        if (i > 30):
            logger.error("Error reading version")
            return "unknown"

    device_version = "unknown"
    line = ser.readline().decode(errors="ignore").rstrip()
    if (line.startswith("  -> ")):
        device_version = strip_controls(line[6:])

    return device_version

async def repeater_loop(ser):

    device_name = await get_repeater_name(ser)
    device_version = await get_repeater_version(ser)

    print(f"{ANSI_BGREEN}Connected!{ANSI_END} Device: {ANSI_BMAGENTA}{device_name}{ANSI_END} version {ANSI_BMAGENTA}{device_version}{ANSI_END}")
    print(f"Type {ANSI_BCYAN}help{ANSI_END} for commands, {ANSI_BCYAN}quit{ANSI_END} to exit, {ANSI_BCYAN}Tab{ANSI_END} for completion")
    print("-" * 50)

    # Setup history and session
    try:
        if os.path.isdir(MCCLI_CONFIG_DIR):
            our_history = FileHistory(MCCLI_REPEATER_HISTORY_FILE)
        else:
            our_history = None
    except Exception:
        our_history = None

    session = PromptSession(
        history=our_history,
        wrap_lines=False,
        mouse_support=False,
        complete_style=CompleteStyle.MULTI_COLUMN
    )

    # Setup key bindings
    bindings = KeyBindings()

    @bindings.add("escape")
    def _(event):
        event.app.current_buffer.cancel_completion()

    # Build prompt
    prompt_base = f"{ANSI_BGRAY}{device_name}{ANSI_MAGENTA}>{ANSI_END} "

    # Setup completer
    completer = NestedCompleter.from_nested_dict(REPEATER_COMMANDS)

    while True:
        try:
            with patch_stdout(raw=True):
                cmd = await session.prompt_async(
                    ANSI(prompt_base),
                    completer=completer,
                    complete_while_typing=False,
                    key_bindings=bindings
                )
        except (KeyboardInterrupt, EOFError):
            break

        cmd = cmd.strip()

        if not cmd:
            continue

        if cmd.lower() in ("quit", "exit", "q"):
            break

        await process_repeater_line(ser, cmd, repeater_name=device_name)


async def mdns_discover(timeout=2):
    """ Browse the network for MeshCore devices advertised through mDNS

        Returns a list of dicts sorted by name, with keys :
            name      : node name (txt record node-name, else instance name)
            host      : mDNS hostname (e.g. "meshcore_mynode.local.") or None
            port      : tcp port
            addresses : list of ip addresses (as strings)
            firmware  : firmware version (txt record) or None

        Returns an empty list if zeroconf is not available or if the
        network can't be browsed.
    """
    if not ZEROCONF_AVAILABLE:
        return []

    found = {}
    pending = set()

    async def resolve(zc, service_type, name):
        info = AsyncServiceInfo(service_type, name)
        if await info.async_request(zc, 2000):
            addresses = info.parsed_addresses()
            if info.port and addresses:
                # the instance name is sanitized by the firmware (meshcore_<name>),
                # the real node name is in the node-name txt record
                props = {k.decode(errors="replace"): v.decode(errors="replace")
                         for k, v in (info.properties or {}).items() if v is not None}
                found[name] = {
                    "name": props.get("node-name") or name.removesuffix("." + service_type),
                    "host": info.server,
                    "port": info.port,
                    "addresses": addresses,
                    "firmware": props.get("firmware-version"),
                }

    def on_service_change(zeroconf, service_type, name, state_change):
        if state_change is ServiceStateChange.Added:
            task = asyncio.ensure_future(resolve(zeroconf, service_type, name))
            pending.add(task)
            task.add_done_callback(pending.discard)

    aiozc = None
    browser = None
    try:
        aiozc = AsyncZeroconf()
        browser = AsyncServiceBrowser(aiozc.zeroconf, MDNS_SERVICE,
                                      handlers=[on_service_change])
        await asyncio.sleep(timeout)
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
    except OSError as e:
        logger.info(f"mDNS discovery not available: {e}")
    finally:
        if browser is not None:
            await browser.async_cancel()
        if aiozc is not None:
            await aiozc.async_close()

    return sorted(found.values(), key=lambda s: s["name"])

async def main(argv):
    """ Do the job """
    global HAS_CLI_CMD
    json_output = JSON
    debug = False
    address = ADDRESS
    device = None
    port = 5000
    hostname = None
    serial_port = None
    baudrate = 115200
    repeater_mode = False
    timeout = 2
    pin = None
    first_device = False
    quiet = False
    force_interactive = False
    serial_dtr = None
    serial_rts = None

    # basic logger configuration (was removed from meshcore_py)
    logging.basicConfig(level=logging.INFO)

    # If there is an address in config file, use it by default
    # unless an arg is explicitely given
    if os.path.exists(MCCLI_ADDRESS) :
        with open(MCCLI_ADDRESS, encoding="utf-8") as f :
            address = f.readline().strip()

    try:
        opts, args = getopt.getopt(argv, "a:d:s:ht:p:b:fjDhvSlT:Pc:Crqi", ["pin="])
    except getopt.GetoptError:
        print("Unrecognized option, use -h to get more help")
        command_usage()
        return 1
    for opt, arg in opts :
        match opt:
            case "-i" :
                force_interactive = True
            case "-c" :
                if arg == "off":
                    process_event_message.color = False
            case "-C":
                interactive_loop.classic = not interactive_loop.classic
            case "-r":  # repeater mode (raw text CLI)
                repeater_mode = True
            case "-d" : # name specified on cmdline
                address = arg
            case "-a" : # address specified on cmdline
                address = arg
            case "-P" : # pairing
                pin = True
            case "--pin" : # pairing with a given pin
                pin = arg
            case "-s" : # serial port
                if ":" in arg:
                    serial_opts=arg.split(":",1)[1].split(',')
                    arg=arg.split(":")[0]
                    for opt in serial_opts:
                        try:
                            name = opt.split('=')[0].lower().strip()
                            if name == 'dtr':
                                val = opt.split('=')[1].lower()
                                serial_dtr = True if val == 'true' or val == '1' or val == 'on' else False
                            elif name == 'rts':
                                val = opt.split('=')[1].lower()
                                serial_rts = True if val == 'true' or val == '1' or val == 'on' else False
                            elif name == 'baudrate' or name == 'baud' or name == 'b':
                                baudrate = int(opt.split('=')[1])
                            else:
                                logger.error(f"Unrecognized serial option {opt}")
                        except ValueError as e:
                            logger.error(f"Bad option format {opt}: {e}")
                        except IndexError as e:
                            logger.error(f"Bad option format {opt}: {e}")
                serial_port = arg
            case "-b" :
                baudrate = int(arg)
            case "-t" :
                if arg.count(":") == 1:
                    port = arg.split(":")[1]
                    hostname = arg.split(":")[0]
                else:
                    hostname = arg
            case "-p" :
                port = int(arg)
            case "-j" :
                json_output=True
                handle_message.json_output=True
            case "-D" :
                debug=True
            case "-h" :
                usage()
                return 0
            case "-T" :
                timeout = parse_duration(arg)
            case "-v":
                version()
                return 0
            case "-f": # connect to first encountered device
                first_device = True
            case "-q": # quiet (turns logger to ERROR only)
                quiet = True
            case "-l" :
                # start mDNS browsing now so it overlaps with the BLE scan
                mdns_task = None
                if ZEROCONF_AVAILABLE and not repeater_mode:
                    mdns_task = asyncio.ensure_future(mdns_discover(timeout=timeout))
                if BLEAK_AVAILABLE and not repeater_mode:
                    print("BLE devices:")
                    try :
                        devices = await BleakScanner.discover(timeout=timeout)
                        if len(devices) == 0:
                            print(" No ble device found")
                        for d in devices :
                            if not d.name is None and d.name.startswith("MeshCore-"):
                                print(f" {d.address}  {strip_controls(d.name, True)}")
                    except (BleakError, BleakDBusError):
                        print(" No BLE HW")
                    print("")
                if mdns_task is not None:
                    print("TCP devices (mDNS):")
                    services = await mdns_task
                    if len(services) == 0:
                        print(" No mDNS device found")
                    for s in services:
                        print(f" {s['addresses'][0] + ':' + str(s['port']):<22} {strip_controls(s['name'], True)}")
                    print("")
                print("Serial ports:")
                ports = serial.tools.list_ports.comports()
                for port, desc, hwid in sorted(ports):
                    print(f" {port:<18} {desc} [{hwid}]")
                return 0
            case "-S" :
                choices = []
                # start mDNS browsing now so it overlaps with the BLE scan
                mdns_task = None
                if ZEROCONF_AVAILABLE and not repeater_mode:
                    mdns_task = asyncio.ensure_future(mdns_discover(timeout=timeout))
                if BLEAK_AVAILABLE and not repeater_mode:
                    try :
                        devices = await BleakScanner.discover(timeout=timeout)
                        for d in devices:
                            if not d.name is None and d.name.startswith("MeshCore-"):
                                choices.append(({"type":"ble","device":d}, f"{d.address:<22} {strip_controls(d.name, True)}"))
                    except (BleakError, BleakDBusError):
                        logger.info("No BLE Device")
                if mdns_task is not None:
                    services = await mdns_task
                    for s in services:
                        choices.append(({"type":"tcp","address":s['addresses'][0],"port":s['port']}, f"{s['addresses'][0] + ':' + str(s['port']):<22} {strip_controls(s['name'], True)}"))
                ports = serial.tools.list_ports.comports()
                for port, desc, hwid in sorted(ports):
                    choices.append(({"type":"serial","port":port}, f"{port:<22} {desc}"))
                if len(choices) == 0:
                    logger.error("No device found, exiting")
                    return 1

                result = await radiolist_dialog(
                    title="MeshCore-cli device selector",
                    text="Choose the device to connect to :",
                    values=choices
                ).run_async()

                if result is None:
                    logger.info("No choice made, exiting")
                    return 1

                if result["type"] == "ble":
                    device = result["device"]
                elif result["type"] == "serial":
                    serial_port = result["port"]
                elif result["type"] == "tcp":
                    hostname = result["address"]
                    port = result["port"]
                else:
                    logger.error("Invalid choice")
                    return 1

    if (debug==True):
        logger.setLevel(logging.DEBUG)
    elif (json_output or quiet) :
        logger.setLevel(logging.ERROR)

    # Repeater mode - raw text CLI over serial
    if repeater_mode:
        if serial_port is None:
            logger.error("Repeater mode (-r) requires serial port (-s)")
            command_usage()
            return 1

        ser = await setup_repeater_serial(serial_port, baudrate)

        logger.debug(f"Serial port opened: {ser}")

        if (len(args) > 0) :
            await process_repeater_line(ser, " ".join(args))
        else:
            await repeater_loop(ser)

        ser.close()
        logger.info(f"{ANSI_BGRAY}Disconnected from repeater.{ANSI_END}")
        return 0

    mc = None
    if not hostname is None : # connect via tcp
        try:
            mc = await MeshCore.create_tcp(host=hostname, port=port, debug=debug, only_error=json_output)
        except Exception as err:
            if ZEROCONF_AVAILABLE and not repeater_mode and hostname and not (':' in hostname or hostname.replace('.', '').isdigit()):
                logger.debug(f"Error trying to connect via TCP: {err} ... trying mDNS")
                services = await mdns_discover(timeout=timeout)
                mc = None
                name = hostname.lower()
                srv = None
                for s in services:
                    if name == s['name'].lower(): # priorize exact match
                        srv = s
                        break
                if srv is None:
                    for s in services:
                        if name in s['name'].lower() or s['host'] and name in s['host'].lower():
                            srv = s
                            break
                if srv:
                    hostname = srv['addresses'][0]
                    port = srv['port']
                else:
                    print(f"Could not find {hostname} with mDNS")
                    return 1

                try:
                    mc = await MeshCore.create_tcp(host=hostname, port=port, debug=debug, only_error=json_output)
                except Exception:
                    print("Could not connect via TCP")
                    return 1
            else:
                print(f"Could not connect via TCP err:{err}")
                return 1
    elif not serial_port is None : # connect via serial port
        mc = await MeshCore.create_serial(port=serial_port, baudrate=baudrate, debug=debug, only_error=json_output, dtr=serial_dtr, rts=serial_rts)
        if mc is None: # did not connect
            logger.error("To connect to a repeater, use -r option.")
    elif BLEAK_AVAILABLE : # connect via ble
        client = None
        if device or (address and len(address.split(":"))) == 6 :
            pass
        elif address and len(address) == 36 and len(address.split("-")) == 5:
            client = BleakClient(address) # mac uses uuid, we'll pass a client
        else:
            if address == "":
                logger.info(f"Searching first MC BLE device")
            else:
                logger.info(f"Scanning BLE for device matching {address}")
            try:
                devices = await BleakScanner.discover(timeout=timeout)
            except (BleakError, BleakDBusError):
                print("BLE connection asked (default behaviour), but no BLE HW found")
                print("Call meshcore-cli with -h for some more help (on commands)")
                command_usage()
                return 1

            found = False
            for d in devices:
                if not d.name is None and d.name.startswith("MeshCore-") and\
                        (address is None or address in d.name) :
                    address=d.address
                    device=d
                    logger.info(f"Found device {strip_controls(d.name, True)} {d.address}")
                    found = True
                    break
                elif d.address == address : # on a mac, address is an uuid
                    device = d
                    logger.info(f"Found device {strip_controls(d.name, True)} {d.address}")
                    found = True
                    break

            if not found :
                logger.info(f"Couldn't find device {address}")
                return 1

        try :
            mc = await MeshCore.create_ble(address=address, device=device, client=client, debug=debug, only_error=json_output, pin=pin)
        except (BleakError, BleakDBusError):
            print("BLE connection asked (default behaviour), but no BLE HW found")
            print("Call meshcore-cli with -h for some more help (on commands)")
            command_usage()
            return 1
        except ConnectionError :
            logger.info("Error while connecting, retrying once ...")
            if first_device :
                address = "" # reset address to change device if first_device was asked
            if device is None and client is None: # Search for device
                logger.info(f"Scanning BLE for device matching {address}")
                devices = await BleakScanner.discover(timeout=timeout)
                found = False
                for d in devices:
                    if not d.name is None and d.name.startswith("MeshCore-") and\
                            (address is None or address in d.name) :
                        address=d.address
                        device=d
                        logger.info(f"Found device {strip_controls(d.name, True)} {d.address}")
                        found = True
                        break
                    elif d.address == address : # on a mac, address is an uuid
                        device = d
                        logger.info(f"Found device {strip_controls(d.name, True)} {d.address}")
                        found = True
                        break
                if not found :
                    logger.info(f"Couldn't find device {address}")
                    return 1
            try :
                mc = await MeshCore.create_ble(address=address, device=device, client=client, debug=debug, only_error=json_output, pin=pin)
            except ConnectionError :
                logger.error("Can't connect to node, exiting")
                return 1

        # Store device address in configuration
        if os.path.isdir(MCCLI_CONFIG_DIR) :
            with open(MCCLI_ADDRESS, "w", encoding="utf-8") as f :
                if not device is None:
                    f.write(device.address)
                elif not address is None:
                    f.write(address)

    if mc is None:
        return 1

    strip_received_controls(mc)

    handle_message.mc = mc # connect meshcore to handle_message
    handle_advert.mc = mc
    handle_path_update.mc = mc
    handle_log_rx.mc = mc

    mc.subscribe(EventType.ADVERTISEMENT, handle_advert)
    mc.subscribe(EventType.PATH_UPDATE, handle_path_update)
    mc.subscribe(EventType.NEW_CONTACT, handle_new_contact)
    mc.subscribe(EventType.RX_LOG_DATA, handle_log_rx)
    mc.subscribe(EventType.PUSHED_TELEMETRY, handle_telemetry)

    mc.auto_update_contacts = True
    mc.set_decrypt_channel_logs(True)

    res = await mc.commands.send_device_query()
    if res.type == EventType.ERROR :
        logger.error(f"Error while querying device: {res}")
        return 1

    if os.path.isdir(MCCLI_CONFIG_DIR) :
        log_message.file = MCCLI_CONFIG_DIR + (mc.self_info["name"].replace("/","")) + ".msgs"

    if res.payload["fw ver"] >= 14 :
        HAS_CLI_CMD = True

    if (json_output or quiet) :
        logger.setLevel(logging.ERROR)
    else :
        if res.payload["fw ver"] > 2 :
            logger.info(f"Connected to {mc.self_info['name']} running on a {res.payload['ver']} ({res.payload['fw ver']}) fw.")
        else :
            logger.info(f"Connected to {mc.self_info['name']}.")

    if os.path.exists(MCCLI_INIT_SCRIPT) and not json_output :
        logger.debug(f"Executing init script : {MCCLI_INIT_SCRIPT}")
        print(await process_script(mc, MCCLI_INIT_SCRIPT, json_output, sink=sys.stdout), end="")

    device_init_script = MCCLI_CONFIG_DIR + mc.self_info["name"] + ".init"
    if os.path.exists(device_init_script) :
        logger.info(f"Executing device init script : {device_init_script}")
        print(await process_script(mc, device_init_script, json_output, sink=sys.stdout), end="")
    else:
        logger.debug(f"No device init script for {mc.self_info['name']}")

    if len(args) > 0 :
        if args[-1] == "interactive" or args[-1] == "chat" or args[-1] == "im":
            force_interactive = True
             
        res = await process_cmds(mc, args, json_output=json_output, sink=sys.stdout)
        if not res :
            logger.error(f"Problem while executing {args}")
            return 1

    if len(args) == 0 or force_interactive :
        await interactive_loop(mc, json_output=json_output)

    return 0

def cli():
    try:
        return asyncio.run(main(sys.argv[1:]))
    except KeyboardInterrupt:
        # This prevents the KeyboardInterrupt traceback from being shown
        print("\nExited cleanly")
        return 130
    except Exception as e:
        print(f"Error: {e}")
        traceback.print_exc()
        return 1

if __name__ == '__main__':
    sys.exit(cli())
