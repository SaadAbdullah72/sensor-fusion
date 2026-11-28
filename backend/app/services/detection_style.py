CLASS_COLORS = {
    "person": "#E5484D",
    "car": "#1E88E5",
    "truck": "#5E35B1",
    "motorcycle": "#00897B",
    "boat": "#00ACC1",
    "umbrella": "#FB8C00",
    "kite": "#D81B60",
    "surfboard": "#7CB342",
    "bus": "#F4B400",
    "bicycle": "#8E24AA",
    "watercraft": "#26A69A",
    "trailer": "#9E9D24",
    "cart": "#6D4C41",
    "vehicle": "#78909C",
    "ship": "#304FFE",    
    "building": "#FF7043",
}
DEFAULT_COLOR = "#607D8B"
DEFAULT_MIN_CONF = 0.5  # persons below this are mostly footprints and shadows


def color_for(class_name: str) -> str:
    return CLASS_COLORS.get(class_name, DEFAULT_COLOR)