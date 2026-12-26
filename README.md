# meshcore-cli

meshcore-cli : CLI interface to MeshCore companion app over BLE, TCP or Serial

## About

meshcore-cli is a tool that connects to your companion radio node (meshcore client) over BLE, TCP or Serial and lets you interact with it from a terminal using a command line interface.

You can send commands as parameters to the meshcore-cli command (from your shell) either interactively or through a script.

There is also an interactive mode (this is the default when no command is passed). In interactive mode you can enter a contact (another client a repeater, a sensor or a room) and interact with it. For clients, interaction consists in sending/receiving messages. For repeaters, rooms or sensors it will directly give you the remote cli (you can still send messages to rooms using double quote prefix or msg command).

By default meshcore-cli interacts with companion radios (through BLE, Serial or TCP). A serial repeater mode has been introduced, which is triggered using `-r`, which mainly adds line editing, history and completion to the serial interface, adds time syncing through `clock sync` and let you download/upload regions specs from a file.

Also, most meshcore companions only have one interface compiled in at a time. So you can't connect via Serial to a node, which has been compiled as a BLE companion.

Note: work on a v2 is underway, see [mccli2](https://github.com/fdlamotte/mccli2).

## Install

Meshcore-cli depends on the [python meshcore](https://github.com/meshcore-dev/meshcore_py) package. You can install both via `pip` or `pipx` using either of the commands:

<pre>
$ pip install meshcore-cli
$ pipx install meshcore-cli
</pre>

It will install you `meshcore-cli` and `meshcli`, which is an alias to the former.

You can use the flake under [nix](https://nixos.org/):

<pre>
$ nix --extra-experimental-features 'nix-command flakes' run github:meshcore-dev/meshcore-cli#meshcore-cli
</pre>

If you want meshcore-cli to remember last BLE device, you should have some `$HOME/.config/meshcore` where configuration for meschcore-cli will be stored (if not it will use first device it finds).

## Usage

<pre>
$ meshcli &lt;args&gt; &lt;commands&gt;
</pre>

If using BLE, don't forget to pair your device first (using `bluetoothctl` for instance on Linux) or meshcli won't be able to communicate. There is a device selector for BLE, you'll just have to use `meshcli -S` to select your device, subsequent calls to meshcli will be send to that device.

### Configuration

Configuration files are stored in `$HOME/.config/meshcore`

If the directory exists, default BLE address and history will be stored there.

If there is an initialization script file called `init`, it will be executed just before the commands provided on command line are executed (and after evaluation of the arguments).

Init files can also be defined for a given device, meshcore-cli will look for `<device-name>.init` file in configuration directory (useful to specify timeout for contacts that are behind bridges with `contact_timeout` command).

### Arguments

Arguments mostly deals with connection to the node

<pre>
    -h : prints this help
    -v : prints version
    -i : force interactive mode even if there are commands (replaces chat command)
    -j : json output (disables init file)
    -D : debug
    -S : scan for devices and show a selector
    -l : list available ble/tcp (mDNS)/serial devices and exit
    -T &lt;timeout&gt;    : timeout for the ble/mDNS scan (-S and -l) default 2s
    -a &lt;address&gt;    : specifies device address (can be a name)
    -d &lt;name&gt;       : filter meshcore devices with name or address
    -P              : forces pairing via the OS
    -t &lt;hostname&gt;   : connects via tcp/ip
    -p &lt;port&gt;       : specifies tcp port (default 5000)
    -s &lt;port&gt;       : use serial port &lt;port&gt;
    -b &lt;baudrate&gt;   : specify baudrate
    -C              : toggles classic mode for prompt
    -c &lt;on/off&gt;     : disables most of color output if off
</pre>

### Available Commands

Commands are given after arguments, they can be chained and some have shortcuts. Also prefixing a command with a dot `.` will force it to output json instead of synthetic result.

<pre>
    ?&lt;cmd&gt; may give you some more help about cmd
  General commands
    script &lt;filename&gt;      : execute commands in filename
    infos                  : print informations about the node      i
    self_telemetry         : print own telemtry                     t
    card                   : export this node URI                   e
    ver                    : firmware version                       v
    reboot                 : reboots node
    sleep &lt;secs&gt;           : sleeps for a given amount of secs      s
    wait_key               : wait until user presses &lt;Enter&gt;        wk
    apply_to &lt;f&gt; &lt;cmds&gt;    : sends cmds to contacts matching f      at
    alias &lt;key&gt; &lt;cmd&gt;      : create an alias for key, see ?alias
    aliases                : list all aliases
    aliases_load           : load aliases from a file
    handler_attach &lt;d&gt; &lt;c&gt; : attach c as a handler for d (rxlog|msgs|chan_data|telemetry)
    handler_detach &lt;n&gt;     : detach an handler (from its handle n)
    timer &lt;s&gt; &lt;c&gt;          : runs command c every s seconds
    timer_cancel &lt;n&gt;       : cancels a timer (from its handle n)
    timers                 : lists current timers
  Messaging
    msg &lt;name&gt; &lt;msg&gt;       : send message to node by name           m  {
    wait_ack               : wait an ack                            wa }
    chan &lt;nb&gt; &lt;msg&gt;        : send message to channel number &lt;nb&gt;    ch
    public &lt;msg&gt;           : send message to public channel (0)     dch
    recv                   : reads next msg                         r
    wait_msg               : wait for a message and read it         wm
    sync_msgs              : gets all unread msgs from the node     sm
    msgs_subscribe         : display msgs as they arrive            ms
    mute [contact|chan]    : hide its msgs, kept until unmute or "to"
                             without arg, lists muted contacts/channels
    unmute [contact|chan]  : display kept msgs and stop muting
                             without arg, unmutes all
    focus                  : only show msgs of current contact
    unfocus                : shows msgs for all unmuted contacts
    unread                 : gets unread message number for muted ct
    get_channels           : prints all channel info
    get_channel &lt;n&gt;        : get info for channel (by number or name)
    set_channel n nm k     : set channel info (nb, name, key)
    remove_channel &lt;n&gt;     : remove channel (by number or name)
    scope &lt;s&gt;              : sets node's flood scope
  Management
    advert                 : sends advert                           a
    floodadv               : flood advert
    get &lt;param&gt;            : gets a param, \"get help\" for more
    set &lt;param&gt; &lt;value&gt;    : sets a param, \"set help\" for more
    time &lt;epoch&gt;           : sets time to given epoch
    clock                  : get current time
    clock sync             : sync device clock                      st
    node_discover &lt;filter&gt; : discovers nodes based on their type    nd
    cli &lt;cmd&gt;              : executes cli command cmd
    send_raw &lt;pkt&gt;         : sends a raw packet (hex string)
  Contacts
    contacts / list        : gets contact list                      lc
    reload_contacts        : force reloading all contacts           rc
    contact_info &lt;ct&gt;      : prints information for contact ct      ci
    contact_timeout &lt;ct&gt; v : sets temp default timeout for contact
    share_contact &lt;ct&gt;     : share a contact with others            sc
    export_contact &lt;ct&gt;    : get a contact's URI                    ec
    import_contact &lt;URI&gt;   : import a contact from its URI          ic
    remove_contact &lt;ct&gt;    : removes a contact from this node
    path &lt;ct&gt;              : diplays path for a contact
    disc_path &lt;ct&gt;         : discover new path and display          dp
    reset_path &lt;ct&gt;        : resets path to a contact to flood      rp
    change_path &lt;ct&gt; &lt;pth&gt; : change the path to a contact           cp
    change_flags &lt;ct&gt; &lt;f&gt;  : change contact flags (tel_l|tel_a|star)cf
    req_telemetry &lt;ct&gt;     : prints telemetry data as json          rt
    sub_telemetry          : subscribes to push telemetry
    req_mma &lt;ct&gt;           : requests min/max/avg for a sensor      rm
    req_acl &lt;ct&gt;           : requests access control list for sensor
    pending_contacts       : show pending contacts
    add_pending &lt;pending&gt;  : manually add pending contact
    flush_pending          : flush pending contact list
  Repeaters
    login &lt;name&gt; &lt;pwd&gt;     : log into a node (rep) with given pwd   l
    logout &lt;name&gt;          : log out of a repeater
    cmd &lt;name&gt; &lt;cmd&gt;       : sends a command to a repeater (no ack) c  [
    wmt8                   : wait for a msg (reply) with a timeout     ]
    req_status &lt;name&gt;      : requests status from a node            rs
    req_neighbours &lt;name&gt;  : requests for neighbours in binary form rn
    req_owner_info &lt;name&gt; : prints firmware, name and owner (login) roi
    trace &lt;path&gt;           : run a trace, path is comma separated
</pre>

### Interactive Mode

aka Instant Message or chat mode ...

Chat mode lets you interactively interact with your node or remote nodes. It is automatically triggered when no option is given on the command line and can be summoned using the `-i` parameter.

You'll get a prompt with the name of your node. From here you can type meshcore-cli commands. The prompt has history and a basic completion (pressing tab will display possible command or argument options).

The `to` command is specific to chat mode, it lets you enter the recipient for next command. By default you're on your node but you can enter other nodes or public rooms. Here are some examples :

- `to <dest>` : will enter dest (node or channel)
- `to /`, `to ~` : will go to the root (your node)
- `to ..` : will go to the last node (it will switch between the two last nodes, this is just a 1-depth history)
- `to !` : will switch to the node you received last message from

When you are in a node, the behaviour will depend on the node type, if you're on a chat node, it will send messages by default and you can chat. On a repeater or a room server, it will send commands (autocompletion has been set to comply with the CommonCli class of meshcore). To send a message through a room you'll have to prefix the message with a quote or use the send command.

The `/` character is used to bypass the node you have currently selected using `to`:
- `/<cmd>` issues cmd command on the root
- `/<node>/<cmd>` will send cmd to selected node
- `/<dest> <msg>` will send msg to dest (channel or node)

You can redirect output of a command using `>`, `>>` or `|` symbols at the start of a line, followed by a file or a shell command :
- `>`: redirects the output to a file in overwrite mode
- `>>`: redirects to the file in append mode
- `|`: redirects to the input of shell command (pipe)

You can also do the other way around and use the output of a shell script or command in a meshcore command, this is done by prefixing the line with `<|` (for input pipe), followed by the shell command (between quotes if it contains spaces) and the meshcli line. Use `{}` or `{0}` as default placeholder in your meshcli line, it will be replaced with the output of the shell command. You can also specify your own key between `<` and `|` (and chain the input pipes):
- `<name| whoami set name {name}`: will give your unix username to your node

A single placeholder gets the whole output as one argument. To get several values from one command, use several placeholders: the output is split on whitespace and the last one gets the remainder.
- `<| "uname -sn" echo "{1} runs {0}"`: evaluates the `uname` command and separates host from os.

Another separator can be given after a `;`, it can be any string not containing `|` (empty fields are then kept):
- `<day,time;_| "date +%A_%H:%M" echo "{day} at {time}"`: splits the output of `date` on `_`

If you start the line with `.` it activates `json_output` for this execution, letting you output json for feeding `jq`.

Some examples are available in the [examples scripts directory](scripts).

#### Flood Scope in interactive mode

Flood scope has recently been introduced in meshcore (from `v1.10.0`). It limits the scope of packets to regions, using transport codes in the frame.

When entering chat mode, scope will be set to "0" meaning default scope of the node will be used (settable using `set default_scope`). The scope will not be shown on the prompt.

You can switch scope using the `scope` command or postfixing the `to` command with `%<scope>`, this is a temporary scope that will be shown on the prompt. If you want to send unscoped message, do it by issuing `scope *`.

Scope can also be applied to a command using `%` before the scope name. For instance `login%#Morbihan` will limit diffusion of the login command (which is usually sent flood to get the path to a repeater) to the `#Morbihan` region.

#### Channel echoes

It's sometimes interesting to know the path taken by a message received from a channel or which repeaters have repeated a sent message.

The app give you the information by listening `rx_log` from the device, when obtained the information is attached to the message and can be read.

In meshcore-cli I went lower-level by implementing channel echoes. When activated (with `/set channel_echoes on`), all the channel messages will be printed on the terminal along with the SNR and path taken. When sending a message, you'll have all the repeats from 0-hop repeaters as echoes, and when a message is received, you should see information about the received message, but also all the instances of the same message that might have reached you from another path.

In the example below, a msg has been sent between two repeaters, 21 and 25. 25 repeated the message and 21 the repeat and both echoes came back to the node with different SNRs.

```
f1down/#fdl|*> 8
#fdl f1down: 8                                                 [25] -4.75-112
#fdl f1down: 8                                               [2521]  1.00-109
```

#### Aliases

You can set aliases to quickly access complex commands. Aliases are managed using the `alias` command (see `?alias` from meshcore-cli). They can then be recalled prefixing your line with `@`.

You can use placeholders using python format syntax `{}`, which will be replaced by parameters given on the command line. The special `{c}` placeholder is used to specify contact name, when in a contact it will be replaced by the contact name, and outside by the first parameter.

Aliases can be saved using a redirection `> filename aliases` and loaded from a json file using `aliases_load`. For instance you can add in your `init` file a `aliases_load ~/.config/meshcore/aliases.json` to load your own aliases at startup (there is no default aliases file).

#### Handlers

Shell processes can be attached to `rxlog`, `msgs`, `chan_data` or `telemetry` using `handler_attach` and `handler_detach` commands.

For instance:
```
handler_attach rxlog cat
```

Will print out the content of `rx_log` as it comes in.

#### Timers

`timer [-j] [-x] [-n<count>] [-c<contact>] [-s<scope>] <s> <line>` runs `line` every `s` seconds.

 - `-c` sets the contact the line is run from (`~` for root).
 - `-s` sets the scope for the line (default is the current scope of the node).
 - `-j` forces json output for the timed line.
 - `-x` executes the line immediately instead of waiting `s` seconds for the first run.
 - `-n` runs the line `count` times and then disarms the timer (default: runs until cancelled). For instance `timer -x -n3 10m "chan 1 hi"` sends the message right away, then 2 more times at 10 minute intervals.

`timers` lists the running timers and `timer_cancel <n>` cancels timer `n`.

From the command line, timers only run while a command is waiting, so end the command list with `sleep <s>` or `wk` (`meshcli timer 60 "chan 1 hi" sleep 3600`). In chat mode, a `sleep` or `wk` holds up timers until it returns.

### Contact management

To receive a message from another user, it is necessary to have its public key. This key is stored on a contact list in the device, and this list has a finite size (50 when meshcore started, now over 350 for most devices).

By default contacts are automatically added to the device contact list when an advertisement is received, so as soon as you receive an advert, you can talk with your buddy.

With growing number of users, it becomes necessary to manage contact list and one of the ways is to add contacts manually to the device. This is done by turning on `manual_add_contacts`. Once this option has been turned on, a pending list is built by meshcore-cli from the received adverts. You can view the list issuing a `pending_contacts` command, flush the list using `flush_pending` or add a contact from the list with `add_pending` followed by the key of the contact or its name (both will be auto-completed with tab).

This feature only really works in interactive mode.

Note: There is also an `auto_update_contacts` setting that has nothing to do with adding contacts, it permits to automatically sync contact lists between device and meshcore-cli (when there is an update in name, location or path).

### Issuing batch commands to contacts with apply to

`apply_to <f> <cmd>` : applies cmd to contacts matching filter `<f>` it can be used to apply the same command to a pool of repeaters, or remove some contacts matching a condition.

Filter is constructed with comma separated fields :
 
- `u`, matches modification time `<` or `>` than a timestamp (can also be days hours or minutes ago if followed by `d`,`h` or `m`)
- `t`, matches the type (1: client, 2: repeater, 3: room, 4: sensor)
- `h`, matches number of hops
- `d`, direct, similar to `h>-1`
- `f`, flood, similar to `h<0` or `h=-1`

Commands should be written as if in interactive mode, if writing from the commandline don't forget to use commas to clearly delimit fields.
                    
Note: Some commands like `contact_name` (aka `cn`), `reset_path` (aka `rp`), `forget_password` (aka `fp`) can be chained. There is also a `sleep` command taking an optional time parameter. The sleep will be issued after the command, it helps limiting rate through repeaters ...
                   
#### Examples

```
  # removes all clients that have not been updated in last 2 days
  at u<2d,t=1 remove_contact
  # gives traces to repeaters that have been updated in the last 24h and are direct
  at t=2,u>1d,d cn trace
  # tries to do flood login to all repeaters
  at t=2 rp login
```

## Examples

<pre>
# gets info from first ble MC device it finds (was -s but now used for serial port)
$ meshcore-cli -d "" infos
INFO:meshcore:Scanning for devices
INFO:meshcore:Found device : C2:2B:A1:D5:3E:B6: MeshCore-t114_fdl
INFO:meshcore:BLE Connection started
{
    "adv_type": 1,
    "tx_power": 22,
    "max_tx_power": 22,
    "public_key": "993acd42fc779962c68c627829b32b111fa27a67d86b75c17460ff48c3102db4",
    "adv_lat": 47.794,
    "adv_lon": -3.428,
    "radio_freq": 869.525,
    "radio_bw": 250.0,
    "radio_sf": 11,
    "radio_cr": 5,
    "name": "t114_fdl"
}

# getting time
$ meshcli -a C2:2B:A1:D5:3E:B6 clock
INFO:meshcore:BLE Connection started
Current time : 2025-04-18 08:19:26 (1744957166)

# If you're familiar with meshcli, you should have noted that 
# now output is not json only, to get json output, use -j 
# or prefix your commands with a dot
$ meshcli -a C2:2B:A1:D5:3E:B6 .clock
INFO:meshcore:BLE Connection started
{
    "time": 1744957249
}

# Using -j, meshcli will return replies in json format ...
$ meshcli -j -a C2:2B:A1:D5:3E:B6 clock
{
    "time": 1744957261
}

# So if I reboot the node, and want to set time, I can chain the commands
# and get that kind of output (even better by feeding it to jq)
$ meshcli reboot
INFO:meshcore:BLE Connection started
$ meshcli -j clock clock sync clock | jq -c
{ "time": 1715770371 }
{ "ok": "time synced" }
{ "time": 1745996105 }

# Now check if time is ok with human output (I don't read epoch time yet)
$ meshcli clock
INFO:meshcore:BLE Connection started
Current time : 2025-04-30 08:56:27 (1745996187)

# Now you'll probably want to send some messages ... 
# For that, there is the msg command, wait_ack
$ meshcli msg Techo_fdl "Hello T-Echo" wa
INFO:meshcore:BLE Connection started
Msg acked

# I can check the message on the techo
$ meshcli -d Techo sm
INFO:meshcore:Scanning for devices
INFO:meshcore:Found device : DE:B6:D0:68:D5:62: MeshCore-Techo_fdl
INFO:meshcore:BLE Connection started
t114_fdl(0): Hello T-Echo

# And reply using json output for more verbosity
# here I've used jq with -cs to get a compact array
$ meshcli msg t114_fdl hello wa | jq -cs
[{"type":0,"expected_ack":"4802ed93","suggested_timeout":2970},{"code":"4802ed93"}]

# But this could have been done interactively using the chat mode
# Here from the techo side. Note that un-acked messages will be
# signaled with an ! at the start of the prompt (or red color in color mode)
$ meshcli -i
INFO:meshcore:BLE Connection started
Interactive mode, most commands from terminal chat should work.
Use "to" to selects contact, "list" to list contacts, "send" to send a message ...
Line starting with "$" or "." will issue a meshcli command.
"quit" or "q" will end interactive mode
t114_fdl(D): Hello T-Echo
EnsibsRoom> Hi
!EnsibsRoom> to t114_fdl
t114_fdl> Hi
t114_fdl(D): It took you long to reply ...
t114_fdl> I forgot to set the recipient with the to command
t114_fdl(D): It happens ...
t114_fdl> 

# Loging into repeaters and sending commands is also possible
# directly from the chat, because we can use meshcli commands ;)
$ meshcli chat (pending msgs are shown at connexion ...)
INFO:meshcore:BLE Connection started
Interactive mode, most commands from terminal chat should work.
Use "to" to selects contact, "list" to list contacts, "send" to send a message ...
Line starting with "$" or "." will issue a meshcli command.
"quit" or "q" will end interactive mode
Techo_fdl(0): Cool to receive some msgs from you
Techo_fdl(D): Hi
Techo_fdl(D): I forgot to set the recipient with the to command
FdlRoom> login password
Login success
FdlRoom> clock
FdlRoom(0): 06:40 - 18/4/2025 UTC
FdlRoom>
</pre>
