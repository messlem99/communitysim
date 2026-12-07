"""Continuous policy training and evaluation over the configured EMS interface."""

from math import fsum

import gymnasium as gym
import numpy as np

from .models import Port
from .runtime import Simulation


class ContinuousPorts:
    def __init__(self, exposed, bounds, observations=None):
        available = tuple(name for name, entry in exposed.items() if entry["access"] == "read")
        self.measurements = tuple(observations) if observations is not None else available
        if set(self.measurements) - set(available) or len(set(self.measurements)) != len(self.measurements):
            raise ValueError("policy observations must be distinct readable controller ports")
        self.commands = tuple(bounds)
        limits = []
        for name, (low, high) in bounds.items():
            entry = exposed.get(name)
            if entry is None or entry["access"] != "write":
                raise ValueError(f"{name}: no writable EMS signal")
            port = Port(**entry["port"])
            if port.choices is not None:
                raise ValueError(f"{name}: continuous actions require a continuous port")
            if port.check(low, name) >= port.check(high, name):
                raise ValueError(f"{name}: action bounds must be ordered")
            limits.append((low, high))
        if not limits:
            raise ValueError("at least one action is required")
        self.action_space = gym.spaces.Box(-1, 1, shape=(len(limits),), dtype=np.float64)
        self.limits = tuple(limits)
        count = len(self.measurements)
        self.observation_space = gym.spaces.Dict({
            "values": gym.spaces.Box(-np.inf, np.inf, shape=(count,), dtype=np.float64),
            "available": gym.spaces.Box(0, 1, shape=(count,), dtype=np.int8),
            "progress": gym.spaces.Box(0, 1, shape=(1,), dtype=np.float64),
        })

    def observation(self, frame, progress):
        values = [frame.get(name, {}).get("value") for name in self.measurements]
        return {
            "values": np.array([0 if value is None else value for value in values], dtype=np.float64),
            "available": np.array([value is not None for value in values], dtype=np.int8),
            "progress": np.array([progress], dtype=np.float64),
        }

    def commands_for(self, action):
        action = np.asarray(action, dtype=np.float64)
        if not self.action_space.contains(action):
            raise ValueError("action is outside the configured space")
        return {
            name: float((1 - fraction) * low + fraction * high)
            for name, (low, high), fraction in zip(
                self.commands, self.limits, (action + 1) / 2, strict=True
            )
        }


def policy_adapter(factory, bounds, *, observations=None):
    """Adapt a per-run callable policy that returns a normalized action vector."""

    def bind(manifest, config, steps, run_id):
        ports = ContinuousPorts(manifest["ems"], bounds, observations)
        if run_id is None:
            return None
        policy = factory()

        def decide(frame):
            prepared = ports.observation(frame["measurements"], frame["index"] / steps)
            return ports.commands_for(policy(prepared))

        return decide

    return bind


class Environment(gym.Env):
    def __init__(self, experiment, bounds, reward, *, observations=None):
        self.simulation = Simulation(experiment)
        self.reward = reward
        self.length = len(experiment.gateway)
        self.period = experiment.controller_period
        self.ports = ContinuousPorts(experiment.model.manifest()["ems"], bounds, observations)
        self.action_space = self.ports.action_space
        self.observation_space = self.ports.observation_space
        self.measurements = self.ports.measurements
        self.commands = self.ports.commands
        self.limits = self.ports.limits

    def observation(self):
        index = len(self.simulation.rows)
        frame = self.simulation.frame()["measurements"] if index < self.length else {}
        return self.ports.observation(frame, index / self.length)

    def reset(self, *, seed=None, options=None):
        super().reset(seed=seed)
        self.simulation.reset()
        return self.observation(), {}

    def step(self, action):
        commands = self.ports.commands_for(action)
        rewards = [float(self.reward(self.simulation.step(commands)))]
        for _ in range(min(self.period - 1, self.length - len(self.simulation.rows))):
            rewards.append(float(self.reward(self.simulation.step({}))))
        terminated = len(self.simulation.rows) == self.length
        reward = fsum(rewards)
        Port("reward").check(reward, "reward")
        return self.observation(), reward, terminated, False, {}
