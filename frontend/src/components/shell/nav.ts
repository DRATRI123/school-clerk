import {
  ArrowLeftRight,
  BookOpen,
  CalendarCheck,
  CalendarDays,
  FileSpreadsheet,
  FileText,
  GraduationCap,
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
  { href: "/students/", label: "students", icon: GraduationCap, perm: "student.read" },
  { href: "/students/gr/", label: "grRegister", icon: BookOpen, perm: "student.read" },
  { href: "/students/attendance/", label: "attendance", icon: CalendarCheck, perm: "student.read" },
  { href: "/registers/", label: "inwardOutward", icon: Inbox, perm: "register.read" },
];
