"""Config flow: one entry per CAN interface, subentries for what to read."""

from __future__ import annotations

import glob
import logging
import os
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    SOURCE_RECONFIGURE,
    ConfigEntry,
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryFlow,
    OptionsFlow,
    SubentryFlowResult,
)
from homeassistant.const import CONF_NAME
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
)

from . import kcd_path
from .canbus import list_can_interfaces
from .const import (
    CONF_ACCURACY,
    CONF_BUS,
    CONF_CONDITION_SIGNAL,
    CONF_CONDITION_VALUE,
    CONF_ENCODER_MODE,
    CONF_FAULT,
    CONF_INTERFACE,
    CONF_INVERT,
    CONF_KCD_FILE,
    CONF_LONG_PRESS,
    CONF_MAPPING,
    CONF_MESSAGE,
    CONF_MIN_INTERVAL,
    CONF_ONLY_CHANGES,
    CONF_RECORD_ALL,
    CONF_REST,
    CONF_SIGNAL,
    CONF_SIGNALS,
    DEFAULT_GPS_INTERVAL,
    DEFAULT_MIN_INTERVAL,
    DOMAIN,
    FORD_BUTTON_CONDITION,
    FORD_BUTTONS,
    FORD_ENCODERS,
    FORD_GPS,
    FORD_GPS_NEGATIVE,
    GPS_COORDINATE_KEYS,
    GPS_EXTRAS,
    KCD_DIR,
    SUBENTRY_BUTTONS,
    SUBENTRY_ENCODER,
    SUBENTRY_GPS,
    SUBENTRY_MESSAGE,
)
from .handlers import EncoderMode, find_bus_signal, format_mapping, parse_mapping
from .kcd import Bus, KcdError, Message, Signal, load

_LOGGER = logging.getLogger(__name__)


def _select(
    options: list[SelectOptionDict] | list[str],
    *,
    multiple: bool = False,
    custom: bool = False,
) -> SelectSelector:
    return SelectSelector(
        SelectSelectorConfig(
            options=options,
            multiple=multiple,
            custom_value=custom,
            mode=SelectSelectorMode.DROPDOWN,
        )
    )


def _seconds(maximum: float = 60) -> NumberSelector:
    return NumberSelector(
        NumberSelectorConfig(
            min=0,
            max=maximum,
            step=0.5,
            unit_of_measurement="s",
            mode=NumberSelectorMode.BOX,
        )
    )


class KcdCanConfigFlow(ConfigFlow, domain=DOMAIN):
    """Add a CAN interface with its KCD file."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize the flow."""
        self._data: dict[str, Any] = {}
        self._buses: list[str] = []

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Interface, KCD file and name."""
        errors: dict[str, str] = {}
        if user_input is not None:
            await self.async_set_unique_id(user_input[CONF_INTERFACE])
            self._abort_if_unique_id_configured()
            try:
                buses = await self.hass.async_add_executor_job(
                    load, kcd_path(self.hass, user_input[CONF_KCD_FILE])
                )
            except KcdError as err:
                _LOGGER.warning("KCD file not usable: %s", err)
                errors[CONF_KCD_FILE] = "invalid_kcd"
            else:
                self._data = dict(user_input)
                self._buses = list(buses)
                if len(self._buses) == 1:
                    return self._create(self._buses[0])
                return await self.async_step_bus()

        interfaces, files = await self.hass.async_add_executor_job(self._discover)
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_INTERFACE, default=interfaces[0] if interfaces else "can0"
                ): _select(interfaces, custom=True),
                vol.Required(CONF_KCD_FILE): _select(files, custom=True),
                vol.Required(CONF_NAME): str,
            }
        )
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
            errors=errors,
            description_placeholders={"folder": self.hass.config.path(KCD_DIR)},
        )

    def _discover(self) -> tuple[list[str], list[str]]:
        folder = self.hass.config.path(KCD_DIR)
        files = sorted(
            os.path.relpath(p, self.hass.config.config_dir)
            for p in glob.glob(os.path.join(folder, "*.kcd"))
        )
        return list_can_interfaces(), files

    async def async_step_bus(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The KCD file defines several buses."""
        if user_input is not None:
            return self._create(user_input[CONF_BUS])
        return self.async_show_form(
            step_id="bus",
            data_schema=vol.Schema({vol.Required(CONF_BUS): _select(self._buses)}),
        )

    def _create(self, bus: str) -> ConfigFlowResult:
        return self.async_create_entry(
            title=self._data[CONF_NAME],
            data={
                CONF_INTERFACE: self._data[CONF_INTERFACE],
                CONF_KCD_FILE: self._data[CONF_KCD_FILE],
                CONF_BUS: bus,
            },
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Return the options flow."""
        return KcdCanOptionsFlow()

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        """Messages, buttons and GPS."""
        return {
            SUBENTRY_MESSAGE: MessageSubentryFlow,
            SUBENTRY_BUTTONS: ButtonsSubentryFlow,
            SUBENTRY_ENCODER: EncoderSubentryFlow,
            SUBENTRY_GPS: GpsSubentryFlow,
        }


class KcdCanOptionsFlow(OptionsFlow):
    """Record all identifiers (for writing a KCD file)."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Manage the options."""
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_RECORD_ALL,
                        default=self.config_entry.options.get(CONF_RECORD_ALL, False),
                    ): BooleanSelector()
                }
            ),
        )


class _CanSubentryFlow(ConfigSubentryFlow):
    """Common helpers: the KCD bus of the loaded entry."""

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}

    @property
    def _reconfiguring(self) -> bool:
        return self.source == SOURCE_RECONFIGURE

    def _bus(self) -> Bus | None:
        entry = self._get_entry()
        if entry.state is not ConfigEntryState.LOADED:
            return None
        return entry.runtime_data.bus

    def _signal_options(self, bus: Bus) -> list[str]:
        return bus.signal_references()

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Change an existing subentry."""
        subentry = self._get_reconfigure_subentry()
        self._data = {CONF_NAME: subentry.title, **subentry.data}
        return await self.async_step_user()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Overridden by the subclasses."""
        raise NotImplementedError

    def _finish(self, data: dict[str, Any]) -> SubentryFlowResult:
        data = {k: v for k, v in data.items() if v not in (None, "")}
        title = data.pop(CONF_NAME)
        if self._reconfiguring:
            return self.async_update_and_abort(
                self._get_entry(),
                self._get_reconfigure_subentry(),
                title=title,
                data=data,
            )
        return self.async_create_entry(title=title, data=data)


class MessageSubentryFlow(_CanSubentryFlow):
    """A message as a device with one entity per selected signal."""

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Choose the message."""
        if (bus := self._bus()) is None:
            return self.async_abort(reason="entry_not_loaded")
        if user_input is not None:
            if user_input[CONF_MESSAGE] != self._data.get(CONF_MESSAGE):
                self._data.pop(CONF_SIGNALS, None)
                self._data[CONF_NAME] = user_input[CONF_MESSAGE].replace("_", " ")
            self._data[CONF_MESSAGE] = user_input[CONF_MESSAGE]
            return await self.async_step_signals()
        options = [
            SelectOptionDict(value=m.name, label=m.label)
            for m in sorted(bus.messages.values(), key=lambda m: m.name.lower())
        ]
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_MESSAGE,
                        default=self._data.get(CONF_MESSAGE, vol.UNDEFINED),
                    ): _select(options)
                }
            ),
        )

    async def async_step_signals(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Choose the signals and the update interval."""
        bus = self._bus()
        assert bus is not None
        message = bus.messages[self._data[CONF_MESSAGE]]
        errors: dict[str, str] = {}
        if user_input is not None:
            if not user_input.get(CONF_SIGNALS):
                errors[CONF_SIGNALS] = "no_signals"
            else:
                return self._finish({**self._data, **user_input})
        options = [
            SelectOptionDict(
                value=s.name, label=f"{s.name} [{s.unit}]" if s.unit else s.name
            )
            for s in message.signals.values()
        ]
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_NAME, default=self._data.get(CONF_NAME, message.name)
                ): TextSelector(),
                vol.Required(
                    CONF_SIGNALS,
                    default=self._data.get(CONF_SIGNALS, list(message.signals)),
                ): _select(options, multiple=True),
                vol.Required(
                    CONF_MIN_INTERVAL,
                    default=self._data.get(CONF_MIN_INTERVAL, DEFAULT_MIN_INTERVAL),
                ): _seconds(),
            }
        )
        return self.async_show_form(
            step_id="signals",
            data_schema=schema,
            errors=errors,
            description_placeholders={"message": message.label},
        )


class _SignalSubentryFlow(_CanSubentryFlow):
    """Pick a message first, then one of its signals, then the details."""

    _message: str | None = None

    def _default_signal(self, message: Message) -> str:
        """Preselected signal of a newly chosen message."""
        return next(iter(message.signals))

    def _prefill(self, message: Message, signal: Signal) -> None:
        """Fill ``self._data`` when a new signal was chosen."""

    async def async_step_details(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Overridden by the subclasses."""
        raise NotImplementedError

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Choose the message."""
        if (bus := self._bus()) is None:
            return self.async_abort(reason="entry_not_loaded")
        if user_input is not None:
            self._message = user_input[CONF_MESSAGE]
            return await self.async_step_signal()
        current = self._data.get(CONF_SIGNAL, "").partition(".")[0]
        options = [
            SelectOptionDict(value=m.name, label=m.label)
            for m in sorted(bus.messages.values(), key=lambda m: m.name.lower())
            if m.signals
        ]
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_MESSAGE,
                        default=current if current in bus.messages else vol.UNDEFINED,
                    ): _select(options)
                }
            ),
        )

    async def async_step_signal(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Choose the signal of the message (skipped if there is only one)."""
        bus = self._bus()
        assert bus is not None and self._message is not None
        message = bus.messages[self._message]
        if user_input is None and len(message.signals) == 1:
            user_input = {CONF_SIGNAL: next(iter(message.signals))}
        if user_input is not None:
            reference = f"{message.name}.{user_input[CONF_SIGNAL]}"
            if reference != self._data.get(CONF_SIGNAL):
                self._prefill(message, message.signals[user_input[CONF_SIGNAL]])
            self._data[CONF_SIGNAL] = reference
            return await self.async_step_details()
        current_message, _, current_signal = self._data.get(CONF_SIGNAL, "").partition(
            "."
        )
        default = (
            current_signal
            if current_message == message.name and current_signal in message.signals
            else self._default_signal(message)
        )
        options = [
            SelectOptionDict(value=sig.name, label=_signal_label(sig))
            for sig in message.signals.values()
        ]
        return self.async_show_form(
            step_id="signal",
            data_schema=vol.Schema(
                {vol.Required(CONF_SIGNAL, default=default): _select(options)}
            ),
            description_placeholders={"message": message.label},
        )


def _signal_label(signal: Signal) -> str:
    """Signal name with unit or value labels as a hint."""
    if signal.labels:
        shown = ", ".join(list(signal.labels.values())[:3])
        more = ", …" if len(signal.labels) > 3 else ""
        return f"{signal.name} ({shown}{more})"
    if signal.unit:
        return f"{signal.name} [{signal.unit}]"
    return signal.name


class ButtonsSubentryFlow(_SignalSubentryFlow):
    """Button presses as an event entity."""

    def _default_signal(self, message: Message) -> str:
        """Ford: Button; otherwise the first signal with value labels."""
        if "Button" in message.signals:
            return "Button"
        for signal in message.signals.values():
            if signal.labels:
                return signal.name
        return super()._default_signal(message)

    def _prefill(self, message: Message, signal: Signal) -> None:
        mapping = FORD_BUTTONS.get(message.name) or format_mapping(signal.labels)
        condition = FORD_BUTTON_CONDITION.get(message.name, ("", None))
        self._data.update(
            {
                CONF_NAME: message.name.replace("_", " "),
                CONF_MAPPING: mapping,
                CONF_CONDITION_SIGNAL: condition[0],
                CONF_CONDITION_VALUE: condition[1],
            }
        )

    async def async_step_details(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Button names and optional condition."""
        bus = self._bus()
        assert bus is not None
        message, signal = bus.signal(self._data[CONF_SIGNAL])
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                parse_mapping(user_input.get(CONF_MAPPING, ""))
            except ValueError:
                errors[CONF_MAPPING] = "invalid_mapping"
            if (
                user_input.get(CONF_CONDITION_SIGNAL)
                and user_input.get(CONF_CONDITION_VALUE) is None
            ):
                errors[CONF_CONDITION_VALUE] = "condition_value_missing"
            if not errors:
                data = {**self._data, **user_input}
                if not data.get(CONF_CONDITION_SIGNAL):
                    data.pop(CONF_CONDITION_SIGNAL, None)
                    data.pop(CONF_CONDITION_VALUE, None)
                elif data.get(CONF_CONDITION_VALUE) is not None:
                    data[CONF_CONDITION_VALUE] = int(data[CONF_CONDITION_VALUE])
                data[CONF_LONG_PRESS] = round(float(data.get(CONF_LONG_PRESS) or 0), 1)
                return self._finish(data)
        others = [s for s in message.signals if s != signal.name]
        defaults = {**self._data, **(user_input or {})}
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_NAME, default=defaults.get(CONF_NAME, "")
                ): TextSelector(),
                vol.Required(
                    CONF_MAPPING, default=defaults.get(CONF_MAPPING, "")
                ): TextSelector(TextSelectorConfig(multiline=True)),
                vol.Optional(
                    CONF_CONDITION_SIGNAL,
                    description={
                        "suggested_value": defaults.get(CONF_CONDITION_SIGNAL) or None
                    },
                ): _select(others),
                vol.Optional(
                    CONF_CONDITION_VALUE,
                    description={"suggested_value": defaults.get(CONF_CONDITION_VALUE)},
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=0, max=2**32 - 1, step=1, mode=NumberSelectorMode.BOX
                    )
                ),
                vol.Required(
                    CONF_LONG_PRESS, default=defaults.get(CONF_LONG_PRESS, 0)
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=0,
                        max=5,
                        step=0.1,
                        unit_of_measurement="s",
                        mode=NumberSelectorMode.BOX,
                    )
                ),
            }
        )
        return self.async_show_form(
            step_id="details",
            data_schema=schema,
            errors=errors,
            description_placeholders={"signal": self._data[CONF_SIGNAL]},
        )


class EncoderSubentryFlow(_SignalSubentryFlow):
    """A rotary knob (relative movement) as an event entity."""

    def _default_signal(self, message: Message) -> str:
        for reference in FORD_ENCODERS:
            name, _, signal = reference.partition(".")
            if name == message.name and signal in message.signals:
                return signal
        return super()._default_signal(message)

    def _prefill(self, message: Message, signal: Signal) -> None:
        ford_rest = FORD_ENCODERS.get(f"{message.name}.{signal.name}")
        self._data.update(
            {
                CONF_NAME: f"{message.name} {signal.name}".replace("_", " "),
                CONF_ENCODER_MODE: EncoderMode.OFFSET.value
                if ford_rest is not None
                else EncoderMode.COUNTER.value,
                CONF_REST: ford_rest if ford_rest is not None else 0,
            }
        )

    async def async_step_details(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Mode, rest value, direction."""
        if user_input is not None:
            data = {**self._data, **user_input}
            data[CONF_REST] = int(data.get(CONF_REST) or 0)
            return self._finish(data)
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_NAME, default=self._data.get(CONF_NAME, "")
                ): TextSelector(),
                vol.Required(
                    CONF_ENCODER_MODE,
                    default=self._data.get(CONF_ENCODER_MODE, EncoderMode.OFFSET),
                ): SelectSelector(
                    SelectSelectorConfig(
                        options=[m.value for m in EncoderMode],
                        translation_key=CONF_ENCODER_MODE,
                        mode=SelectSelectorMode.LIST,
                    )
                ),
                vol.Required(
                    CONF_REST, default=self._data.get(CONF_REST, 0)
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=0, max=2**32 - 1, step=1, mode=NumberSelectorMode.BOX
                    )
                ),
                vol.Required(
                    CONF_INVERT, default=self._data.get(CONF_INVERT, False)
                ): BooleanSelector(),
                vol.Required(
                    CONF_ONLY_CHANGES, default=self._data.get(CONF_ONLY_CHANGES, False)
                ): BooleanSelector(),
            }
        )
        return self.async_show_form(
            step_id="details",
            data_schema=schema,
            description_placeholders={"signal": self._data[CONF_SIGNAL]},
        )


class GpsSubentryFlow(_CanSubentryFlow):
    """Device tracker plus speed/altitude/heading/satellites."""

    def _prefill(self, bus: Bus) -> dict[str, Any]:
        prefill: dict[str, Any] = {}
        for key, name in FORD_GPS.items():
            if reference := find_bus_signal(bus, [name]):
                prefill[key] = reference
        if "lat_hemisphere" in prefill:
            prefill.update(FORD_GPS_NEGATIVE)
        return prefill

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Latitude and longitude signals."""
        if (bus := self._bus()) is None:
            return self.async_abort(reason="entry_not_loaded")
        if not self._data:
            self._data = {CONF_NAME: "GPS", **self._prefill(bus)}
        if user_input is not None:
            self._data = {
                **{
                    k: v
                    for k, v in self._data.items()
                    if not k.startswith(("lat_", "lon_"))
                },
                **user_input,
            }
            return await self.async_step_extras()
        signals = self._signal_options(bus)
        fields: dict[Any, Any] = {
            vol.Required(
                CONF_NAME, default=self._data.get(CONF_NAME, "GPS")
            ): TextSelector()
        }
        for prefix in ("lat", "lon"):
            for part in GPS_COORDINATE_KEYS:
                key = f"{prefix}_{part}"
                marker = vol.Required if part == "degrees" else vol.Optional
                fields[
                    marker(key, description={"suggested_value": self._data.get(key)})
                ] = _select(signals)
            fields[
                vol.Optional(
                    f"{prefix}_negative",
                    description={
                        "suggested_value": self._data.get(f"{prefix}_negative")
                    },
                )
            ] = NumberSelector(
                NumberSelectorConfig(
                    min=0, max=255, step=1, mode=NumberSelectorMode.BOX
                )
            )
        return self.async_show_form(step_id="user", data_schema=vol.Schema(fields))

    async def async_step_extras(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Accuracy, fault flag, extra sensors and update interval."""
        bus = self._bus()
        assert bus is not None
        if user_input is not None:
            data = {
                **{
                    k: v
                    for k, v in self._data.items()
                    if k
                    not in (*GPS_EXTRAS, CONF_ACCURACY, CONF_FAULT, CONF_MIN_INTERVAL)
                },
                **user_input,
            }
            for key in ("lat_negative", "lon_negative"):
                if data.get(key) is not None:
                    data[key] = int(data[key])
            return self._finish(data)
        signals = self._signal_options(bus)
        fields: dict[Any, Any] = {}
        for key in (CONF_ACCURACY, CONF_FAULT, *GPS_EXTRAS):
            fields[
                vol.Optional(key, description={"suggested_value": self._data.get(key)})
            ] = _select(signals)
        fields[
            vol.Required(
                CONF_MIN_INTERVAL,
                default=self._data.get(CONF_MIN_INTERVAL, DEFAULT_GPS_INTERVAL),
            )
        ] = _seconds()
        return self.async_show_form(step_id="extras", data_schema=vol.Schema(fields))
