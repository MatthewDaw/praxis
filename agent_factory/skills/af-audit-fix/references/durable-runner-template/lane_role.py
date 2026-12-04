"""Current lane role owns a stack ahead of retained original-audit metadata."""

def audit_cleanup_allowed(role):
    """Absent legacy role or explicit audit permits audit cleanup; other roles refuse."""
    return role is None or role == 'audit'
