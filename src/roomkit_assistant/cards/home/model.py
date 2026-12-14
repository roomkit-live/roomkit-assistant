"""Device state is a snapshot, never a control endpoint."""

from pydantic import model_validator

from roomkit_assistant.cards.schema import Rows


class Home(Rows):
    kind = "home"
    usage = "title (room), items (label = device, value = confirmed state)."

    @model_validator(mode="after")
    def device_states(self) -> "Home":
        if not self.items or not all(item.value for item in self.items):
            raise ValueError("Provide at least one device and its state")
        return self
