"""Styles local to the conversation's interactive panel."""


def view_style(c: dict[str, str], *, immersive: bool) -> str:
    accent = c["ACCENT_BRAND"]
    base, panel, hover = c["BG_PRIMARY"], c["BG_SECONDARY"], c["BG_TERTIARY"]
    text, body = c["TEXT_PRIMARY"], c["BUBBLE_AI_TEXT"]
    muted = "#C3C1CB" if base == "#1C1C1E" else "#595764"
    title_size = 17 if immersive else 16
    action_padding = 12 if immersive else 8
    return f"""
        #interactiveView, #interactiveView QWidget {{
            background: transparent; color: {text};
        }}
        #interactiveView QFrame#viewSurface {{
            background: {panel}; border: 1px solid {hover}; border-radius: 18px;
        }}
        #interactiveView QFrame#viewCard {{
            background: {base}; border-radius: 12px;
        }}
        #interactiveView QFrame#viewMetrics {{
            background: rgba(148, 122, 230, 0.105); border-radius: 12px;
        }}
        #interactiveView QFrame#viewRule {{ background: {hover}; }}
        #interactiveView QLabel#viewHeader {{
            font-size: {title_size}px; font-weight: 600;
        }}
        #interactiveView QLabel#viewText {{
            font-size: 14px; color: {body};
        }}
        #interactiveView QLabel#viewCaption, #interactiveView QLabel#viewHint {{
            color: {muted}; font-size: 12px;
        }}
        #interactiveView QLabel#viewHeading, #interactiveView QLabel#viewValue {{
            font-size: 17px; font-weight: 600;
        }}
        #interactiveView QLabel#viewTitle {{ font-size: 14px; font-weight: 600; }}
        #interactiveView QPushButton {{
            background: {base}; border-radius: 10px; padding: {action_padding}px 8px;
            border: 1px solid transparent;
        }}
        #interactiveView QPushButton#viewToggle, #interactiveView QPushButton#viewClose {{
            border-radius: 14px; padding: 0; background: {hover};
        }}
        #interactiveView QPushButton#viewToggle,
        #interactiveView QPushButton#viewResize {{
            padding: 0; background: transparent;
        }}
        #interactiveView QPushButton#viewBack {{
            padding: 0; background: transparent; color: {accent}; font-size: 14px;
        }}
        #interactiveView QPushButton#viewTab {{
            padding: 0; background: {base}; border-radius: 9px;
        }}
        #interactiveView QPushButton#viewTab QLabel {{
            font-size: 13px; font-weight: 500; color: {body};
        }}
        #interactiveView QPushButton#viewTab:checked {{
            background: rgba(148, 122, 230, 0.17); border: 1px solid {accent};
        }}
        #interactiveView QPushButton#viewChoice:checked,
        #interactiveView QPushButton#viewSubmit:enabled {{
            background: {accent}; color: {base}; font-weight: 600;
        }}
        #interactiveView QPushButton#viewSubmit:disabled {{ color: {muted}; }}
        #interactiveView QPushButton:hover,
        #interactiveView QPushButton[keyboardFocus="true"] {{
            border: 1px solid {accent};
        }}
        #interactiveView QLineEdit {{
            padding: {action_padding}px 10px; background: {base};
            border: 1px solid {hover}; border-radius: 9px;
        }}
        #interactiveView QLineEdit:focus {{ border-color: {accent}; }}
    """
