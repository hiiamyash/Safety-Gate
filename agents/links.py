"""Shared pieces of the agent's device links (Modbus and OPC UA)."""


class DeviceRefused(Exception):
    """The device (or the Gate in front of it) refused a request. Text starts with REFUSED."""
