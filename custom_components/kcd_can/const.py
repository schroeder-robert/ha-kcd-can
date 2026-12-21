"""Constants for the CAN Bus (KCD) integration."""

from typing import Final

DOMAIN: Final = "kcd_can"
KCD_DIR: Final = "can"

CONF_INTERFACE: Final = "interface"
CONF_KCD_FILE: Final = "kcd_file"
CONF_BUS: Final = "bus"
CONF_RECORD_ALL: Final = "record_all"

SUBENTRY_MESSAGE: Final = "message"
SUBENTRY_BUTTONS: Final = "buttons"
SUBENTRY_GPS: Final = "gps"
SUBENTRY_ENCODER: Final = "encoder"

CONF_MESSAGE: Final = "message"
CONF_SIGNALS: Final = "signals"
CONF_MIN_INTERVAL: Final = "min_interval"

CONF_SIGNAL: Final = "signal"
CONF_MAPPING: Final = "mapping"
CONF_CONDITION_SIGNAL: Final = "condition_signal"
CONF_CONDITION_VALUE: Final = "condition_value"
CONF_LONG_PRESS: Final = "long_press"
CONF_ENCODER_MODE: Final = "encoder_mode"
CONF_REST: Final = "rest"
CONF_INVERT: Final = "invert"
CONF_ONLY_CHANGES: Final = "only_changes"

GPS_COORDINATE_KEYS: Final = ("degrees", "minutes", "fraction", "hemisphere")
GPS_EXTRAS: Final = ("speed", "altitude", "heading", "satellites")
CONF_ACCURACY: Final = "accuracy"
CONF_FAULT: Final = "fault"

DEFAULT_MIN_INTERVAL: Final = 1.0
DEFAULT_GPS_INTERVAL: Final = 2.0

# Prefills for Ford vehicles (ford_cgea1_2_ptcan_2011.kcd)
FORD_GPS: Final = {
    "lat_degrees": "GPS_Latitude_Degrees",
    "lat_minutes": "GPS_Latitude_Minutes",
    "lat_fraction": "GPS_Latitude_Min_dec",
    "lat_hemisphere": "GpsHsphLattSth_D_Actl",
    "lon_degrees": "GPS_Longitude_Degrees",
    "lon_minutes": "GPS_Longitude_Minutes",
    "lon_fraction": "GPS_Longitude_Min_dec",
    "lon_hemisphere": "GpsHsphLongEast_D_Actl",
    "accuracy": "GPS_Pdop",
    "fault": "Gps_B_Falt",
    "speed": "GPS_Speed",
    "altitude": "GPS_MSL_altitude",
    "heading": "GPS_Heading",
    "satellites": "GPS_Sat_num_in_view",
}
FORD_GPS_NEGATIVE: Final = {"lat_negative": 1, "lon_negative": 2}
FORD_BUTTONS: Final = {
    "Media_Steering_Wheel": "48=Command, 97=Previous, 98=Next, 253=Volume Up, 254=Volume Down",
    "Media_Front_Panel": (
        "24=Sound, 31=Power, 50=Seek Previous, 51=Seek Next, 68=Mute, "
        "74=Tune Plus, 75=Tune Minus, 79=Source, 80=Display"
    ),
}
FORD_BUTTON_CONDITION: Final = {"Media_Front_Panel": ("Action", 16)}
# Ford front panel volume knob: 30 = no movement.
FORD_ENCODERS: Final = {"Media_Front_Panel.Direction": 30}
