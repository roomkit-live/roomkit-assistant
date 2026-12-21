"""Styles local to the conversation's interactive panel."""


def view_style(c: dict[str, str], *, immersive: bool) -> str:
    accent = c["ACCENT_BRAND"]
    base, panel, hover = c["BG_PRIMARY"], c["BG_SECONDARY"], c["BG_TERTIARY"]
    text, body = c["TEXT_PRIMARY"], c["BUBBLE_AI_TEXT"]
    muted = "#C3C1CB" if base == "#1C1C1E" else "#595764"
    title_size = 17 if immersive else 16
    action_padding = 12 if immersive else 8
    voice_question = (
        """
        #interactiveView #viewVoiceQuestion QLabel#viewTitle {
            font-size: 21px; font-weight: 600; padding-bottom: 12px;
        }
        #interactiveView #viewVoiceQuestion QPushButton#viewChoice {
            padding: 15px 8px;
        }
        #interactiveView #viewVoiceQuestion QPushButton#viewChoice QLabel#viewButtonText {
            font-size: 15px; padding: 16px 9px;
        }
    """
        if immersive
        else ""
    )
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
        #interactiveView QTextBrowser {{
            padding: 0; border: none; margin: 0;
        }}
        #interactiveView #viewText {{
            font-size: 14px; color: {body};
        }}
        #interactiveView #viewCaption, #interactiveView QLabel#viewHint {{
            color: {muted}; font-size: 12px;
        }}
        #interactiveView QLabel#viewHint {{ min-height: 26px; }}
        #interactiveView QLabel#viewProgress {{
            background: rgba(148, 122, 230, 0.14); border-radius: 12px;
            color: {text}; font-weight: 600; font-size: 13px;
        }}
        #interactiveView #viewHeading, #interactiveView #viewValue {{
            font-size: 17px; font-weight: 600;
        }}
        #interactiveView #viewTitle {{ font-size: 14px; font-weight: 600; }}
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
        #interactiveView QPushButton#viewSubmit:enabled {{ background: {accent}; }}
        #interactiveView QLabel#viewButtonText {{
            padding: {action_padding + 1}px 9px; font-weight: 500;
        }}
        #interactiveView QPushButton#viewChoice QLabel#viewButtonText[chosen="true"],
        #interactiveView QPushButton#viewSubmit QLabel#viewButtonText:enabled {{
            color: {base}; font-weight: 600;
        }}
        #interactiveView QPushButton#viewSubmit QLabel#viewButtonText:disabled {{
            color: {muted};
        }}
        #interactiveView QPushButton:hover,
        #interactiveView QPushButton[keyboardFocus="true"] {{
            border: 1px solid {accent};
        }}
        #interactiveView QLineEdit {{
            padding: {action_padding}px 10px; background: {base};
            border: 1px solid {hover}; border-radius: 9px;
        }}
        #interactiveView QLineEdit:focus {{ border-color: {accent}; }}
        {voice_question}
    """
