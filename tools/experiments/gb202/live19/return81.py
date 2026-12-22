"""Offline RETURN81 state classification. No service, device, grant or admission call."""


def classify_return(*, access_ok, prior_delivery_complete, engine_ready, services_ok,
                    independent_return_ready, hardware_ok, telemetry_fresh,
                    identity_ok, control_fresh, miner_state, demand_active,
                    demand_pause, context_cards, within_300):
    flags = (access_ok, prior_delivery_complete, engine_ready, services_ok,
             independent_return_ready, hardware_ok, telemetry_fresh,
             identity_ok, control_fresh, demand_active, demand_pause, within_300)
    if any(type(value) is not bool for value in flags):
        raise ValueError("non-boolean evidence")
    if miner_state not in ("running", "paused", "stopped", "transition", "hung"):
        raise ValueError("unknown miner state")
    if (type(context_cards) is not list
            or any(type(card) is not int or not 0 <= card < 4 for card in context_cards)
            or len(set(context_cards)) != len(context_cards)):
        raise ValueError("invalid compute evidence")

    service = (access_ok and prior_delivery_complete and engine_ready and services_ok
               and independent_return_ready and hardware_ok and telemetry_fresh)
    current_management = identity_ok and control_fresh and telemetry_fresh
    if miner_state == "paused":
        management = current_management and demand_active and demand_pause
    elif miner_state == "running":
        management = current_management and not demand_active
    else:
        management = False
    compute = (management and miner_state == "running" and not demand_active
               and hardware_ok and telemetry_fresh and set(context_cards) == set(range(4)))
    complete = service and management and compute and within_300

    if not within_300:
        reason = "deadline-exceeded"
    elif not telemetry_fresh:
        reason = "telemetry-unknown"
    elif not service:
        reason = "service-unconfirmed"
    elif not management:
        reason = ("demand-not-yielded" if demand_active and miner_state == "running"
                  else "management-unconfirmed")
    elif not compute:
        reason = "paused-on-demand" if miner_state == "paused" else "compute-unconfirmed"
    else:
        reason = "ready"
    return dict(service_restored=service, management_restored=management,
                compute_ready=compute, return_complete=complete, reason=reason)
