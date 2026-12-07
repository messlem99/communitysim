"""Interval-level message delivery for independent gateway and channel paths."""

from collections import defaultdict


class Communications:
    def __init__(self, experiment):
        self.exp = experiment
        self.pending = defaultdict(list)
        self.active = {}
        self.last_applied = {}
        self.last_scheduled = {}

    def gate_name(self, name):
        return self.exp.model.exposed[name].get("gateway", "default")

    def gateway_online(self, identifier, index):
        online = self.exp.gateways.get(identifier, {}).get("online")
        return bool(self.exp.gateway[index] and (online is None or online[index]))

    def online(self, name, index):
        online = self.exp.channels.get(name, {}).get("online")
        return self.gateway_online(self.gate_name(name), index) and (online is None or bool(online[index]))

    def sample_delay(self, name):
        gate = self.exp.model.gateways[self.gate_name(name)]
        return self.exp.model.exposed[name].get("telemetry_delay", gate["telemetry_delay"])

    def delay(self, name, index):
        gateway = self.gate_name(name)
        path = self.exp.channels.get(name, {})
        settings = self.exp.gateways.get(gateway, {})
        if "command_delay" in path:
            return path["command_delay"][index]
        if "command_delay" in settings:
            return settings["command_delay"][index]
        if gateway == "default":
            return self.exp.command_delay[index]
        return self.exp.model.gateways[gateway]["delay"]

    def commands(self, index, issued):
        arrivals = self.pending.get(index, []).copy()
        scheduled = []
        events = []
        for name, value in issued.items():
            if not self.online(name, index):
                events.append({"channel": name, "issued": index, "status": "offline_at_issue"})
                continue
            gate = self.exp.model.gateways[self.gate_name(name)]
            due = index + self.delay(name, index)
            if gate.get("ordering") == "fifo":
                due = max(due, self.last_scheduled.get(name, index))
            message = (name, value, index)
            scheduled.append((due, message))
            if due == index:
                arrivals.append(message)
        active = {key: pair for key, pair in self.active.items() if pair[1] > index}
        accepted, delivered = {}, {}
        for name, value, origin in arrivals:
            gate = self.exp.model.gateways[self.gate_name(name)]
            if not self.online(name, index):
                status = "offline_at_delivery"
            elif gate.get("ordering") == "latest" and origin < self.last_applied.get(name, -1):
                status = "superseded"
            else:
                status = "delivered"
                target = self.exp.model.exposed[name]["source"]
                active[target] = (value, index + gate["expiry"])
                delivered[target] = value
                accepted[name] = origin
            events.append({"channel": name, "issued": origin, "status": status})
        return active, delivered, events, accepted, scheduled

    def commit(self, index, active, accepted, scheduled):
        self.pending.pop(index, None)
        self.active = active
        self.last_applied.update(accepted)
        for due, message in scheduled:
            self.last_scheduled[message[0]] = due
            if index < due < len(self.exp.gateway):
                self.pending[due].append(message)
