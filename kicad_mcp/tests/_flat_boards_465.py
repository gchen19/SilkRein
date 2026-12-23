"""#465 — four small boards as netlists, one per chip the RP2040 / ESP32 Zephyr
skeleton covers. Hand-built, so they need no kicad-cli; the pin names are the
ones KiCad's stock symbols print."""
from __future__ import annotations


def part(ref: str, value: str, lib: str, pins: dict) -> tuple:
    """``pins``: ``{number: (name, type, net or None)}``."""
    return ref, value, lib, pins


def netlist(parts: list[tuple]) -> dict:
    """A netlist dict in :func:`pin_map.parse_netlist_xml`'s shape."""
    comps, libparts, nets = {}, {}, {}
    for ref, value, lib, pins in parts:
        comps[ref] = {"value": value, "lib": lib, "part": value, "description": "",
                      "keywords": ""}
        libparts[(lib, value)] = [{"num": n, "name": name, "type": kind}
                                  for n, (name, kind, _net) in pins.items()]
        for num, (name, kind, net) in pins.items():
            nets.setdefault(net or f"unconnected-({ref}-{name}-Pad{num})", []).append(
                {"ref": ref, "pin": num, "pinfunction": "", "pintype": kind})
    return {"components": comps, "libparts": libparts, "nets": nets}


def io(name: str, net: str | None = None) -> tuple:
    return name, "bidirectional", net


def _peers(uart: tuple[str, str], i2c: tuple[str, str], spi: tuple[str, str, str, str]) -> list:
    """A UART device, an I2C sensor and an SPI display on the given nets."""
    to_mcu, from_mcu = uart
    return [
        part("U2", "SIM7020", "RF_GSM", {
            "1": ("TXD", "output", to_mcu), "2": ("RXD", "input", from_mcu)}),
        part("U3", "SHT31-DIS", "Sensor_Humidity", {
            "1": ("SDA", "bidirectional", i2c[0]), "4": ("SCL", "input", i2c[1])}),
        part("U4", "ILI9341", "Driver_Display", {
            "1": ("SCK", "input", spi[0]), "2": ("SDI", "input", spi[1]),
            "3": ("SDO", "output", spi[2]), "4": ("CS", "input", spi[3])}),
        part("D1", "LED", "Device", {
            "1": ("K", "passive", "GND"), "2": ("A", "passive", "LED_PWM")}),
        part("R9", "100k", "Device", {
            "1": ("", "passive", "VBAT_SENSE"), "2": ("", "passive", "GND")}),
    ]


def rp2040(flash: str | None = "W25Q16JVSS", crystal: str = "12MHz") -> dict:
    parts = [
        part("U1", "RP2040", "MCU_RaspberryPi", {
            "2": io("GPIO0", "MODEM_UART_RX"), "3": io("GPIO1", "MODEM_UART_TX"),
            "6": io("GPIO4", "SENSOR_I2C_SDA"), "7": io("GPIO5", "SENSOR_I2C_SCL"),
            "8": io("GPIO6", "BUTTON"),
            "27": io("GPIO16", "LCD_SPI_MISO"), "28": io("GPIO17", "LCD_SPI_CS"),
            "29": io("GPIO18", "LCD_SPI_SCK"), "30": io("GPIO19", "LCD_SPI_MOSI"),
            "31": io("GPIO20"), "37": io("GPIO25", "LED_PWM"),
            "38": io("GPIO26/ADC0", "VBAT_SENSE"),
            "46": io("USB_DM", "USB_DM"), "47": io("USB_DP", "USB_DP"),
            "20": ("XIN", "input", "XIN"), "21": ("XOUT", "output", "XOUT"),
            "52": ("QSPI_SCLK", "output", "QSPI_SCLK"),
            "56": ("~{QSPI_SS}", "bidirectional", "QSPI_SS"),
            "57": ("GND", "power_in", "GND")}),
        part("Y1", crystal, "Device:Crystal", {
            "1": ("1", "passive", "XIN"), "2": ("2", "passive", "XOUT")}),
        *_peers(("MODEM_UART_TX", "MODEM_UART_RX"), ("SENSOR_I2C_SDA", "SENSOR_I2C_SCL"),
                ("LCD_SPI_SCK", "LCD_SPI_MOSI", "LCD_SPI_MISO", "LCD_SPI_CS")),
    ]
    if flash is not None:
        parts.append(part("U5", flash, "Memory_Flash", {
            "1": ("~{CS}", "input", "QSPI_SS"), "6": ("CLK", "input", "QSPI_SCLK")}))
    return netlist(parts)


_CAN = part("U6", "SN65HVD230", "Interface_CAN_LIN", {
    "1": ("D", "input", "CAN_TX"), "4": ("R", "output", "CAN_RX")})


def esp32(value: str = "ESP32-WROOM-32E-N8") -> dict:
    return netlist([
        part("U1", value, "RF_Module", {
            "4": ("SENSOR_VP", "input", "VBAT_SENSE"), "5": ("SENSOR_VN", "input", None),
            "6": ("IO34", "input", "UART1_RX"), "8": io("IO32", "UART1_TX"),
            "33": io("IO21", "I2C0_SDA"), "36": io("IO22", "I2C0_SCL"),
            "30": io("IO18", "SPI3_SCK"), "31": io("IO19", "SPI3_MISO"),
            "37": io("IO23", "SPI3_MOSI"), "29": io("IO5", "LCD_SPI_CS"),
            "26": io("IO4", "CAN_TX"), "27": io("IO16", "CAN_RX"),
            "24": io("IO2", "LED_PWM"), "14": io("IO12", "BUTTON"),
            "13": io("IO14", "LEDC_CH3"),
            "3": ("EN", "input", "EN"), "1": ("GND", "power_in", "GND")}),
        _CAN,
        part("R3", "1k", "Device", {
            "1": ("", "passive", "LEDC_CH3"), "2": ("", "passive", "GND")}),
        # the modem's TXD drives the net the ESP32 receives on
        *_peers(("UART1_RX", "UART1_TX"), ("I2C0_SDA", "I2C0_SCL"),
                ("SPI3_SCK", "SPI3_MOSI", "SPI3_MISO", "LCD_SPI_CS"))])


def esp32s3(value: str = "ESP32-S3-WROOM-1-N16R8") -> dict:
    return netlist([
        part("U1", value, "RF_Module", {
            "13": io("USB_D-", "USB_DM"), "14": io("USB_D+", "USB_DP"),
            "37": io("TXD0", "UART0_TX"), "36": io("RXD0", "UART0_RX"),
            "31": io("IO38", "I2C1_SDA"), "32": io("IO39", "I2C1_SCL"),
            "20": io("IO12", "SPI2_SCK"), "19": io("IO11", "SPI2_MOSI"),
            "21": io("IO13", "SPI2_MISO"), "18": io("IO10", "LCD_SPI_CS"),
            "4": io("IO4", "VBAT_SENSE"), "5": io("IO5", "CAN_TX"), "6": io("IO6", "CAN_RX"),
            "7": io("IO7", "LED_PWM"), "26": io("IO45", "BUTTON"),
            "28": io("IO35", "SPARE"), "1": ("GND", "power_in", "GND")}),
        _CAN,
        *_peers(("UART0_RX", "UART0_TX"), ("I2C1_SDA", "I2C1_SCL"),
                ("SPI2_SCK", "SPI2_MOSI", "SPI2_MISO", "LCD_SPI_CS"))])


def esp32c3(value: str = "ESP32-C3-MINI-1-N4") -> dict:
    return netlist([
        part("U1", value, "RF_Module", {
            "31": io("TXD0/IO21", "UART0_TX"), "30": io("RXD0/IO20", "UART0_RX"),
            "18": io("IO4", "SENSOR_SDA"), "19": io("IO5", "SENSOR_SCL"),
            "20": io("IO6", "LCD_SPI_SCK"), "21": io("IO7", "LCD_SPI_MOSI"),
            "5": io("IO2", "LCD_SPI_MISO"), "16": io("IO10", "LCD_SPI_CS"),
            "12": io("IO0", "VBAT_SENSE"), "13": io("IO1", "LED_PWM"),
            "6": io("IO3", "CAN_TX"), "22": io("IO8", "CAN_RX"),
            "1": ("GND", "power_in", "GND")}),
        _CAN,
        *_peers(("UART0_RX", "UART0_TX"), ("SENSOR_SDA", "SENSOR_SCL"),
                ("LCD_SPI_SCK", "LCD_SPI_MOSI", "LCD_SPI_MISO", "LCD_SPI_CS"))])


BOARDS = {"rp2040": rp2040, "esp32": esp32, "esp32s3": esp32s3, "esp32c3": esp32c3}
