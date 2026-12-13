# E-Ink Display Driver Analysis: SSD1680 Core Driver Feasibility

## Displays Under Evaluation

| Display | Model | Size | Resolution | Touch | Driver IC |
|---------|-------|------|-----------|-------|-----------|
| Simple | GDEM0097T61 | 0.97" | 88 x 184 | No | SSD1680 |
| With Touch | GDEY0213B74-T11 | 2.13" | 122 x 250 | Yes (FT6336 I2C) | SSD1680 |

## Confirmation: Both Displays Use the SSD1680

The GDEM0097T61 datasheet explicitly states **"DRIVER IC: SSD1680"** in its mechanical drawing (page 7, `GDEM0097T61-V1.1 new.pdf`).

The GDEY0213B74-T11 datasheet does not name the IC explicitly, but its command table (pages 14-15, `GDEY0213B74-T11.pdf`) is a **1:1 match** with the SSD1680 command table -- same register addresses, same bit fields, same descriptions. Both displays also share identical pin assignments (BUSY, RES#, D/C#, CS#, SCL, SDA, VCI, VDD, VSH1, VGH, VGL, VCOM, etc.) that are signature SSD1680 pins.

The SSD1680 (`SSD1680.pdf`) is a Solomon Systech Active Matrix EPD display driver supporting up to **176 source x 296 gate** outputs. Both displays fit within this:

- GDEM0097T61: 88 source x 184 gate (within 176 x 296)
- GDEY0213B74-T11: 122 source x 250 gate (within 176 x 296)

## SSD1680 Command Register Map Used by Sample Code

Every command in the vendor sample code maps directly to documented SSD1680 registers:

| Hex | SSD1680 Register | Description |
|-----|-----------------|-------------|
| `0x01` | Driver Output Control | Gate line count and scan direction |
| `0x10` | Deep Sleep Mode | Enter low-power deep sleep |
| `0x11` | Data Entry Mode Setting | X/Y increment/decrement and address direction |
| `0x12` | SW Reset | Software reset (all registers except deep sleep) |
| `0x18` | Temperature Sensor Control | Select internal (0x80) or external (0x48) sensor |
| `0x1A` | Write Temperature Register | Manually write temperature value for waveform selection |
| `0x20` | Master Activation | Activate the display update sequence |
| `0x21` | Display Update Control 1 | RAM content options (normal, bypass, inverse) and source output mode |
| `0x22` | Display Update Control 2 | Display update sequence options |
| `0x24` | Write RAM (BW) | Write black/white image data to RAM |
| `0x26` | Write RAM (RED) | Write red image data to RAM (used for 4-gray second plane) |
| `0x2C` | VCOM Voltage | Set VCOM driving voltage |
| `0x3C` | Border Waveform | Configure display border waveform |
| `0x44` | Set RAM X Address Start/End | Define X address window |
| `0x45` | Set RAM Y Address Start/End | Define Y address window |
| `0x4E` | Set RAM X Address Counter | Set current X address pointer |
| `0x4F` | Set RAM Y Address Counter | Set current Y address pointer |

## Current State of Vendor Sample Code

Both sample code projects are **byte-for-byte identical**:

- `Simple/S-GDEM0097T61-FP4G-20240821-1/`
- `With Touch/S-GDEM0097T61-FP4G-20240821/`

Both are configured for the 0.97" display only (`EPD_WIDTH=88`, `EPD_HEIGHT=184`). The "With Touch" sample has **not** been adapted to the 2.13" display's 250x122 resolution -- it is a direct copy of the 0.97" sample.

Key source files (identical in both):

| File | Purpose |
|------|---------|
| `HARDWARE/EPD/Display_EPD_W21.c` | SSD1680 init sequences, update functions, RAM writes, partial update, deep sleep |
| `HARDWARE/EPD/Display_EPD_W21.h` | Resolution defines (`EPD_WIDTH`, `EPD_HEIGHT`) and function prototypes |
| `HARDWARE/EPD/Display_EPD_W21_spi.c` | Bit-bang SPI implementation, GPIO init (STM32F10x-specific) |
| `HARDWARE/EPD/Display_EPD_W21_spi.h` | GPIO pin macros for SPI signals (CS, CLK, MOSI, DC, RST, BUSY) |
| `HARDWARE/GUI/GUI_Paint.c` | Framebuffer drawing primitives (points, lines, rectangles, circles, text) |
| `USER/main.c` | Demo application (full update, fast update, 4-gray, partial update, GUI) |

The sample code uses STM32F10x HAL (`GPIO_SetBits`/`GPIO_ResetBits`) and bit-bang SPI. The SPI header contains the comment `// for solomen solutions` confirming Solomon Systech (SSD1680 manufacturer).

## Differences Between the Two Displays

| Aspect | GDEM0097T61 (Simple) | GDEY0213B74-T11 (Touch) |
|--------|---------------------|------------------------|
| Resolution | 88 x 184 | 122 x 250 |
| SPI display driver IC | SSD1680 | SSD1680 |
| Touch controller | None | FT6336 (I2C, separate from display) |
| Display colors | B/W + 4-gray | B/W |
| Pin count | 18 | 24 (adds VDDIO, VSH2, TSCL, TSDA, BS1) |
| Full update time | ~2 sec | ~3 sec |
| Partial update time | ~0.3 sec | ~0.42 sec |

## Recommended Architecture: Shared SSD1680 Core Driver

Since both displays use the same controller IC, a layered driver architecture avoids code duplication and simplifies porting to the target TI MCU.

### Layer 1: Hardware Abstraction Layer (HAL)

Abstract GPIO and SPI so the same driver code works across MCUs. The current vendor code is STM32F10x-specific.

```
// Platform-specific implementations for:
- spi_write_byte(uint8_t value)
- gpio_set_pin(pin_id)
- gpio_clear_pin(pin_id)
- gpio_read_pin(pin_id)
- delay_ms(uint32_t ms)
```

### Layer 2: SSD1680 Core Driver

All SSD1680 register-level logic, parameterized by display dimensions. This is where ~95% of the display code lives.

```
- ssd1680_init(width, height, config)
- ssd1680_reset()
- ssd1680_full_update(framebuffer)
- ssd1680_fast_update(framebuffer)
- ssd1680_partial_update(x, y, w, h, data)
- ssd1680_4gray_update(framebuffer)
- ssd1680_deep_sleep()
- ssd1680_set_rotation(rotation)
```

### Layer 3: Display Variant Configs

Thin configuration structs or wrappers for each display module.

```
GDEM0097T61:  width=88,  height=184, supports_4gray=true
GDEY0213B74: width=122, height=250, supports_4gray=false
```

### Layer 4 (Separate): FT6336 Touch Driver

I2C touch controller driver, completely independent of the display driver. Only used with the GDEY0213B74-T11. See `FT6336U-DataSheet-V1.0.pdf` for register map.

### Layer 5: Graphics / GUI Library

The existing `GUI_Paint.c` framebuffer drawing library (points, lines, rectangles, circles, text, numbers) is already display-independent -- it operates on a memory buffer. It can be reused as-is with either display.

## Reference Documents

| Document | Location |
|----------|----------|
| SSD1680 datasheet | `Display/SSD1680.pdf` |
| GDEM0097T61 datasheet | `Display/Simple/GDEM0097T61-V1.1 new.pdf` |
| GDEY0213B74-T11 datasheet | `Display/With Touch/GDEY0213B74-T11.pdf` |
| FT6336U touch IC datasheet | `Display/With Touch/FT6336U-DataSheet-V1.0.pdf` |
| Vendor sample code (0.97") | `Display/Simple/S-GDEM0097T61-FP4G-20240821-1/` |
| Vendor sample code (2.13" copy) | `Display/With Touch/S-GDEM0097T61-FP4G-20240821/` |
| Adapter board schematic | `Display/DESPI-C097.pdf` |
| EPD usage guidelines | `Display/ePaper Display Usage Guidelines.pdf` |
