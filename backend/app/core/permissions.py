"""Role-based access control. Built-in roles; tenants can add custom roles."""

from __future__ import annotations

PERMISSIONS = {
    "school.read": "View schools",
    "school.write": "Create/edit schools",
    "employee.read": "View employees",
    "employee.write": "Create/edit employees",
    "employee.delete": "Delete employees",
    "employee.sensitive.read": "View Aadhaar/PAN/bank numbers",
    "employee.sensitive.write": "Edit Aadhaar/PAN/bank numbers",
    "employee.financial.write": "Edit pay and financial fields",
    "service.read": "View service book",
    "service.write": "Add service book entries",
    "service.approve": "Approve service book entries",
    "form.read": "View forms and submissions",
    "form.fill": "Fill forms",
    "form.design": "Design forms and custom fields",
    "formula.manage": "Manage formula definitions",
    "document.generate": "Generate documents",
    "document.template": "Manage document templates",
    "sync.use": "Synchronise devices",
    "sync.resolve": "Resolve synchronisation conflicts",
    "pension.read": "View pension cases and the retirement calendar",
    "pension.write": "Prepare pension cases (inputs, overrides, checklist)",
    "pension.verify": "Verify pension cases prepared by others",
    "pension.rules.manage": "Edit pension rule packs",
    "pension.rules.approve": "Approve pension rule packs for use",
    "leave.read": "View leave balances, applications and register",
    "leave.write": "Enter leave applications, openings and adjustments",
    "leave.approve": "Approve, reject or cancel leave",
    "leave.policy.manage": "Edit and approve leave policies",
    "student.read": "View students, GR register, certificates and attendance",
    "student.write": "Admit students and edit the student master",
    "student.sensitive.read": "View student Aadhaar numbers",
    "student.sensitive.write": "Edit student Aadhaar numbers",
    "certificate.issue": "Issue leaving, bonafide and character certificates",
    "attendance.write": "Mark daily student attendance",
    "register.read": "View the inward/outward register",
    "register.write": "Enter inward/outward register entries",
    "audit.read": "View audit log",
    "member.manage": "Manage users and roles",
    "settings.manage": "Manage workspace settings",
    "billing.manage": "Manage subscription and billing",
}

ALL = frozenset(PERMISSIONS)

_READ = {"school.read", "employee.read", "service.read", "form.read", "student.read", "register.read"}

BUILTIN_ROLES: dict[str, dict] = {
    "owner": {"name_en": "Owner", "name_gu": "માલિક", "permissions": ALL},
    "admin": {"name_en": "Administrator", "name_gu": "વહીવટકર્તા", "permissions": ALL - {"billing.manage"}},
    "headmaster": {
        "name_en": "Headmaster",
        "name_gu": "આચાર્ય",
        "permissions": ALL - {"billing.manage", "member.manage", "settings.manage"},
    },
    "accountant": {
        "name_en": "Accountant",
        "name_gu": "હિસાબનીશ",
        "permissions": _READ
        | {
            "employee.write",
            "employee.financial.write",
            "employee.sensitive.read",
            "service.write",
            "form.fill",
            "document.generate",
            "sync.use",
            "formula.manage",
            "pension.read",
            "pension.write",
            "leave.read",
            "leave.write",
        },
    },
    "clerk": {
        "name_en": "Clerk",
        "name_gu": "કારકુન",
        "permissions": _READ
        | {
            "school.write",
            "employee.write",
            "employee.sensitive.read",
            "employee.sensitive.write",
            "service.write",
            "form.fill",
            "form.design",
            "document.generate",
            "document.template",
            "sync.use",
            "pension.read",
            "pension.write",
            "leave.read",
            "leave.write",
            "student.write",
            "student.sensitive.read",
            "student.sensitive.write",
            "certificate.issue",
            "attendance.write",
            "register.write",
        },
    },
    "data_entry": {
        "name_en": "Data entry operator",
        "name_gu": "ડેટા એન્ટ્રી ઓપરેટર",
        "permissions": _READ
        | {
            "employee.write",
            "service.write",
            "form.fill",
            "sync.use",
            "leave.read",
            "leave.write",
            "student.write",
            "attendance.write",
            "register.write",
        },
    },
    "teacher": {
        "name_en": "Teacher",
        "name_gu": "શિક્ષક",
        "permissions": {
            "school.read",
            "form.read",
            "form.fill",
            "document.generate",
            "student.read",
            "attendance.write",
        },
    },
    "viewer": {"name_en": "Viewer", "name_gu": "દર્શક", "permissions": _READ},
}


def role_permissions(role: str, custom_roles: dict[str, list[str]] | None = None) -> frozenset[str]:
    if custom_roles and role in custom_roles:
        return frozenset(p for p in custom_roles[role] if p in PERMISSIONS)
    spec = BUILTIN_ROLES.get(role)
    return frozenset(spec["permissions"]) if spec else frozenset()
