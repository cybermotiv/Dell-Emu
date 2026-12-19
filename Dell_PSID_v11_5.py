# Dell PSID v11.5 diagnostic slave, ESP32-S3 only
# GPIO4 requires external pull-up. GPIO5 disconnected.
import machine, micropython, time, gc, os
from machine import Pin
if 'ESP32S3' not in os.uname().machine.upper().replace('-', '').replace('_',''):
    raise RuntimeError('ESP32-S3 required')
machine.freq(240000000)
Pin(5, Pin.IN, pull=None)
data = Pin(4, Pin.OPEN_DRAIN, pull=None, value=1)
debug = Pin(6, Pin.OUT, value=0)
print("Dell PSID v11.5 / slave only")
def crc8(buffer):

    crc = 0

    for byte in buffer:

        crc ^= byte

        for i in range(8):

            if crc & 1:
                crc = (crc >> 1) ^ 0x8C
            else:
                crc >>= 1

    return crc


# ============================================================
# 03. ТЕСТОВЫЙ ИДЕНТИФИКАТОР DS2502
# ============================================================

rom = bytearray([
    0x09,  # Family Code DS2502
    0x01,
    0x02,
    0x03,
    0x04,
    0x05,
    0x06
])

rom.append(crc8(rom))

# Буфер контрольного считывания линии



def hex_string(buffer):

    return " ".join(
        "{:02X}".format(b) for b in buffer
    )


print("-" * 50)
print("ROM ID:", hex_string(rom))
print("CRC8:", hex(rom[7]))
print("CRC CHECK:", crc8(rom))



# Select with Dell DC plug disconnected. PSID does not limit current.
print("Dell PSID / 19.5 V only / unplug Dell DC before selecting")
print("Presets (W): 45 60 65 90 100 120 130 150 165 180 210 240 280 330")
print("Custom: any integer 45..330 W. PSID does NOT limit current.")
while True:
    choice = input("Watts: ").strip()
    if len(choice) in (2,3) and all(c in '0123456789' for c in choice):
        watts = int(choice)
        if 45 <= watts <= 330:
            ma = (watts * 2000 + 38) // 39
            print("Required at 19.5 V: at least", ma, "mA")
            if watts > 90:
                print("Unverified profile. Check supply, plug and cable ratings.")
                if watts > 195:
                    print("Exceeds 19.5 V / 10 A bench supply!")
                if input("Type RATED only with adequate hardware, else Enter: ").strip() != "RATED":
                    continue
            break
    print("Enter 45..330")
digits = ("%03d" % watts).encode()
amps10 = ("%03d" % ((watts*20+19)//39)).encode()
profile = b'DELL00AC' + digits + b'195' + amps10 + b'CN0C80234866161R23H8A03'
print("Selected PSID", watts, "W")
crc16 = 0
for byte in profile:
    crc16 ^= byte
    for _ in range(8):
        crc16 = (crc16 >> 1) ^ (0xA001 if crc16 & 1 else 0)
assert len(profile) == 40 and (watts != 90 or crc16 == 0x7C4D)
memory = profile + bytes((crc16 & 255, crc16 >> 8))

memory += bytes([255]) * (128-len(memory))
# Precompute each address so the first read slot needs no Python calls.
power = bytearray(128*130)
for addr in range(128):
    tail = memory[addr:]
    row = bytes([crc8((240,addr,0))]) + tail + bytes([crc8(tail)])
    power[130*addr:130*addr+len(row)] = row
assert power[1040:1044] == bytes([251])+digits
print('06 reply prefix:', hex_string(power[780:786]))

@micropython.viper
def transaction(rom_buffer, power_buffer, rx_buffer, log_buffer) -> int:

    gpio = ptr32(0x6000403C)
    set_reg = ptr32(0x60004008)
    clr_reg = ptr32(0x6000400C)

    tx = ptr8(rom_buffer)
    rx = ptr8(rx_buffer)
    log = ptr8(log_buffer)

    DATA = int(16)   # GPIO4
    DEBUG = int(64)  # GPIO6

    timeout = int(0)

    while gpio[0] & DATA:

        timeout += 1

        if timeout > 500000:
            return -1

    start = int(time.ticks_us())

    timeout = 0

    while (gpio[0] & DATA) == 0:

        timeout += 1

        if timeout > 100000:
            return -2

    duration = int(time.ticks_diff(
        time.ticks_us(), start
    ))

    if duration < 470 or duration > 960:
        return -3

    time.sleep_us(25)

    clr_reg[0] = DATA

    set_reg[0] = DEBUG

    time.sleep_us(120)

    # Wait for a continuous high after Presence. Do not shift or rewrite 99.
    set_reg[0] = DATA
    clr_reg[0] = DEBUG
    released = int(time.ticks_us())
    log[0] = duration & 255
    log[1] = duration >> 8
    high_since = int(-1)
    while True:
        now = int(time.ticks_us())
        age = int(time.ticks_diff(now, released))
        if age > 100:
            return -10
        if gpio[0] & DATA:
            if high_since < 0:
                high_since = age
            elif age - high_since >= 8:
                log[19] = high_since
                break
        else:
            high_since = -1
    previous_edge = released
    command = int(0)
    i = int(0)

    limit = int(8)
    count = int(64)
    while i < limit:

        timeout = 0

        while gpio[0] & DATA:

            timeout += 1

            if timeout > 100000:
                return -4

        start = int(time.ticks_us())

        timeout = 0

        while (gpio[0] & DATA) == 0:

            timeout += 1

            if timeout > 100000:
                return -5

        duration = int(time.ticks_diff(
            time.ticks_us(), start
        ))

        if i < 8:
            log[11+i] = duration if duration < 255 else 255
            log[21] = i+1
            delta = int(time.ticks_diff(start, previous_edge))
            log[22+2*i] = delta & 255
            log[23+2*i] = delta >> 8
            previous_edge = start
        if duration < 20:

            command |= 1 << i

        elif duration < 45 or duration > 90:

            return -6

        i += 1
        if (i & 7) == 0:
            log[2 + (i >> 3)] = (command >> (i - 8)) & 255
            log[2] = i >> 3
        if i == 8:
            if command == 0xCC:
                limit = 32
                count = 32
                tx = ptr8(power_buffer)
            elif command != 0x33:
                return -7

    base = int(0)
    if limit == 32:
        if log[4] != 240 or log[5] > 127 or log[6] != 0:
            return -8
        base = 130 * log[5]
        count = (130 - log[5]) * 8

    i = 0
    previous = int(0)

    while i < count:

        byte_index = i >> 3
        bit_index = i & 7

        bit = (tx[base + byte_index] >> bit_index) & 1

        timeout = 0

        while gpio[0] & DATA:

            timeout += 1

            if timeout > 100000:
                return -100 - i

        if bit == 0:

            clr_reg[0] = DATA
            set_reg[0] = DEBUG

        now = int(time.ticks_us())

        if i > 0:

            interval = int(
                time.ticks_diff(now, previous)
            )

            if interval > 255:
                interval = 255
            if interval < log[7]:
                log[7] = interval
            if interval > log[8]:
                log[8] = interval
            if interval < 45:

                set_reg[0] = DATA
                clr_reg[0] = DEBUG

                return -1000000 - i * 10000 - interval

        log[9] = (i + 1) & 255
        log[10] = (i + 1) >> 8
        previous = now

        time.sleep_us(10)

        if gpio[0] & DATA:

            rx[byte_index] |= 1 << bit_index

        if bit == 0:

            time.sleep_us(25)

            set_reg[0] = DATA
            clr_reg[0] = DEBUG

        timeout = 0

        while (gpio[0] & DATA) == 0:

            timeout += 1

            if timeout > 100000:
                return -9

        i += 1

    return command & 255



rx = bytearray(130)
log = bytearray(38)
blank = bytes(130)
init = bytes((0,0,0,0,0,0,0,255,0,0,0)) + bytes(27)
gc.collect()
print('READY / waiting for reset / GPIO4 =', data.value())
try:
    while True:
        rx[:] = blank
        log[:] = init
        rc = transaction(rom, power, rx, log)
        if rc == -1 or rc == -3:
            continue
        if rc == -2:
            print('LOW timeout')
            while not data.value():
                time.sleep_ms(1)
            continue
        gaps = [log[k]+256*log[k+1] for k in range(22,22+2*log[21],2)]
        print('HIGH_START_us',log[19] if rc != -10 else 'TIMEOUT',
              'FIRST_us',gaps[0] if gaps else '-', 'PERIOD_us',gaps[1:],
              'LOW_us',list(log[11:11+log[21]]))
        slots = log[9] + 256*log[10]
        n = slots // 8
        status = rc
        if rc == -100-slots and slots and slots % 8 == 0:
            status = 'IDLE'
        print('RESET', log[0]+256*log[1], 'CMD', hex_string(log[3:3+log[2]]),
              'RC', status, 'SLOTS', slots, 'BYTES', n,
              'SAMPLE', hex_string(rx[:min(n,16)]))
except KeyboardInterrupt:
    print('Stopped')
finally:
    data.value(1)
    debug.value(0)
