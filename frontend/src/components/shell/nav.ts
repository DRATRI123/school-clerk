import {
  ArrowLeftRight,
  BarChart3,
  CalendarDays,
  FileSpreadsheet,
  FileText,
  FolderOpen,
  Inbox,
  Landmark,
  LayoutDashboard,
  type LucideIcon,
  ScrollText,
  Settings,
  Sigma,
  Users,
} from "lucide-react";

import type { Key } from "@/lib/i18n";

export const NAV: { href: string; label: Key; icon: LucideIcon; perm?: string }[] = [
  { href: "/dashboard/", label: "dashboard", icon: LayoutDashboard },
  { href: "/employees/", label: "employees", icon: Users, perm: "employee.read" },
  { href: "/leave/", label: "leave", icon: CalendarDays, perm: "leave.read" },
  { href: "/pension/", label: "pension", icon: Landmark, perm: "pension.read" },
  { href: "/forms/", label: "forms", icon: FileSpreadsheet, perm: "form.read" },
  { href: "/formulas/", label: "formulas", icon: Sigma },
  { href: "/documents/", label: "documents", icon: FileText, perm: "document.generate" },
  { href: "/sync/", label: "sync", icon: ArrowLeftRight, perm: "sync.use" },
  { href: "/audit/", label: "audit", icon: ScrollText, perm: "audit.read" },
  { href: "/settings/", label: "settings", icon: Settings },
  { href: "/files/", label: "files", icon: FolderOpen, perm: "file.read" },
  { href: "/workflow/", label: "workflow", icon: Inbox, perm: "workflow.read" },
  { href: "/reports/", label: "reports", icon: BarChart3, perm: "report.read" },
];
