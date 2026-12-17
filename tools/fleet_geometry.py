"""One validated Pearl v3 field across fleet launch, receipts and offline replay."""

from dataclasses import dataclass, fields

if __package__:
    from .test_miner_loopback import decode
    from .verify_panel_receipts import solution_for_layout
else:
    from test_miner_loopback import decode
    from verify_panel_receipts import solution_for_layout


_PANELS = {
    "square": (1024, 1024),
    "rect2048": (1024, 2048),
    "rect4096": (1024, 4096),
    "wide": (1024, 8192),
    "compact": (1536, 5120),
}


@dataclass(frozen=True)
class FleetGeometry:
    panel_mode: str
    rows: int
    cols: int
    K: int = 4096
    tile_rows: int = 8
    tile_cols: int = 16

    def __post_init__(self):
        if (type(self.panel_mode) is not str
                or any(type(x) is not int for x in
                       (self.rows, self.cols, self.K, self.tile_rows, self.tile_cols))
                or _PANELS.get(self.panel_mode) != (self.rows, self.cols)
                or (self.K, self.tile_rows, self.tile_cols) != (4096, 8, 16)):
            raise ValueError("invalid fleet geometry")

    @classmethod
    def select(cls, *, panel_mode=None, rows=None, cols=None):
        if panel_mode is None:
            cols = 1024 if cols is None else cols
            panel_mode = next((name for name, (_, width) in _PANELS.items() if width == cols), None)
        if type(panel_mode) is not str or panel_mode not in _PANELS:
            raise ValueError("unknown fleet panel")
        height, width = _PANELS[panel_mode]
        return cls(panel_mode, height if rows is None else rows, width if cols is None else cols)

    @classmethod
    def from_manifest(cls, data):
        values = {f.name: data[f.name] for f in fields(cls) if f.name in data}
        # Only the historical three 1024-row formats ever omitted the other fields.
        if values.keys() == {"cols"} and values["cols"] in (1024, 2048, 4096):
            return cls.select(cols=values["cols"])
        if len(values) != len(fields(cls)):
            raise ValueError("incomplete fleet geometry")
        return cls(**values)

    @property
    def tiles_per_attempt(self):
        return (self.rows // self.tile_rows) * (self.cols // self.tile_cols)

    @property
    def macs_per_tile(self):
        return self.tile_rows * self.tile_cols * self.K

    def decode_proof(self, encoded):
        raw, meta = decode(encoded, self.cols, self.rows)
        solution_for_layout(raw, (self.rows, self.cols, self.K, 128),
                            (self.tile_rows, self.tile_cols))
        return raw, meta
