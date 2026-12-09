"""Public planning and rendering boundary. Persistence belongs to the caller."""
from .actions import plan_memory_action
from .clarify import offer_clarification, plan_clarification
from .growth import profile_job, publish_profile
from .render import render_profile


def plan_action(action, snapshot, at):
    if not isinstance(action, dict) or not isinstance(action.get("action"), str):
        raise ValueError("action is required")
    if snapshot.get("ctx", {}).get("role_id", snapshot["role_id"]) != snapshot["role_id"]:
        raise ValueError("action belongs to another role")
    if action["action"].startswith("clarification_"):
        return plan_clarification(action, snapshot, at)
    return plan_memory_action(action, snapshot, at)


__all__ = ["plan_action", "profile_job", "publish_profile", "render_profile", "offer_clarification"]
