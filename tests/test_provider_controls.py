from apps.api.app.provider_controls import ControlCapability, ProviderControlSurface, require_native_allowlist

def test_native_operations_are_allowlisted():
    require_native_allowlist("kernels.push", {"kernels.push", "kernels.pull"})

def test_unapproved_native_operation_is_rejected():
    try:
        require_native_allowlist("delete_everything", {"kernels.push"})
    except ValueError:
        pass
    else:
        raise AssertionError("unapproved operation must be rejected")

def test_destructive_controls_are_explicit():
    control = ControlCapability(
        operation="delete",
        supported=True,
        description="Destroy a provider resource",
        destructive=True,
        requires_confirmation=True,
    )
    surface = ProviderControlSurface(provider_id="example", capabilities=[control])
    assert surface.capabilities[0].requires_confirmation
