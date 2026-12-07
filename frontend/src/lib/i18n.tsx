"use client";

import { createContext, useCallback, useContext, useEffect, useState } from "react";

export type Lang = "gu" | "en";

// [English, Gujarati]
const DICT = {
  appName: ["SCHOOL CLERK PRO", "સ્કૂલ ક્લાર્ક પ્રો"],
  dashboard: ["Dashboard", "ડેશબોર્ડ"],
  employees: ["Employees", "કર્મચારીઓ"],
  employee: ["Employee", "કર્મચારી"],
  schools: ["Schools", "શાળાઓ"],
  forms: ["Forms", "ફોર્મ"],
  formBuilder: ["Form builder", "ફોર્મ બિલ્ડર"],
  formulas: ["Formulas", "ફોર્મ્યુલા"],
  documents: ["Documents", "દસ્તાવેજો"],
  sync: ["Sync", "સિંક"],
  settings: ["Settings", "સેટિંગ્સ"],
  audit: ["Audit log", "ઓડિટ લોગ"],
  search: ["Search", "શોધો"],
  searchPlaceholder: ["Search name, code, designation…", "નામ, કોડ, હોદ્દો શોધો…"],
  new: ["New", "નવું"],
  add: ["Add", "ઉમેરો"],
  save: ["Save", "સાચવો"],
  saving: ["Saving…", "સાચવી રહ્યા છીએ…"],
  saved: ["Saved", "સાચવ્યું"],
  cancel: ["Cancel", "રદ કરો"],
  delete: ["Delete", "કાઢી નાખો"],
  edit: ["Edit", "ફેરફાર કરો"],
  close: ["Close", "બંધ કરો"],
  back: ["Back", "પાછા"],
  loading: ["Loading…", "લોડ થઈ રહ્યું છે…"],
  noData: ["Nothing here yet", "હજુ કંઈ નથી"],
  total: ["Total", "કુલ"],
  actions: ["Actions", "ક્રિયાઓ"],
  previous: ["Previous", "પાછલું"],
  next: ["Next", "આગળ"],
  signIn: ["Sign in", "લૉગિન કરો"],
  signOut: ["Sign out", "લૉગઆઉટ"],
  register: ["Create account", "ખાતું બનાવો"],
  email: ["Email", "ઇમેઇલ"],
  password: ["Password", "પાસવર્ડ"],
  fullName: ["Full name", "પૂરું નામ"],
  organization: ["School / organization name", "શાળા / સંસ્થાનું નામ"],
  accountType: ["Account type", "ખાતાનો પ્રકાર"],
  acct_individual: ["Individual", "વ્યક્તિગત"],
  acct_school: ["School", "શાળા"],
  acct_organization: ["Multi-school organization", "બહુ-શાળા સંસ્થા"],
  acct_professional: ["Professional (clerk/accountant)", "પ્રોફેશનલ (ક્લાર્ક/હિસાબનીશ)"],
  mfaCode: ["6-digit code from authenticator app", "ઓથેન્ટિકેટર એપનો ૬ અંકનો કોડ"],
  haveAccount: ["Already have an account?", "પહેલેથી ખાતું છે?"],
  noAccount: ["New here?", "નવા છો?"],
  workspace: ["Workspace", "વર્કસ્પેસ"],
  theme: ["Theme", "થીમ"],
  language: ["ગુજરાતી", "English"],
  commandHint: ["Type a command or page…", "આદેશ અથવા પેજ લખો…"],
  // employees
  personal: ["Personal", "વ્યક્તિગત"],
  employment: ["Employment", "નોકરી"],
  financial: ["Financial", "નાણાકીય"],
  sensitive: ["Identity & bank (encrypted)", "ઓળખ અને બેંક (એન્ક્રિપ્ટેડ)"],
  serviceBook: ["Service book", "સેવાપોથી"],
  history: ["Change history", "ફેરફારનો ઇતિહાસ"],
  profile: ["Profile", "પ્રોફાઇલ"],
  newEmployee: ["New employee", "નવો કર્મચારી"],
  addEvent: ["Add service entry", "સેવા નોંધ ઉમેરો"],
  approve: ["Approve", "મંજૂર કરો"],
  approved: ["Approved", "મંજૂર"],
  draft: ["Draft", "ડ્રાફ્ટ"],
  version: ["Version", "આવૃત્તિ"],
  retiringSoon: ["Retiring in the next 12 months", "આગામી ૧૨ માસમાં નિવૃત્ત થનાર"],
  openConflicts: ["Open sync conflicts", "બાકી સિંક સંઘર્ષો"],
  activeEmployees: ["Active employees", "સક્રિય કર્મચારીઓ"],
  formsCount: ["Forms", "ફોર્મ"],
  // formulas
  expression: ["Formula", "ફોર્મ્યુલા"],
  testValues: ["Test values", "ચકાસણી કિંમતો"],
  result: ["Result", "પરિણામ"],
  functions: ["Functions", "ફંક્શન્સ"],
  validFormula: ["Formula is valid", "ફોર્મ્યુલા માન્ય છે"],
  asOf: ["Calculate as of", "ગણતરીની તારીખ"],
  previewNotice: [
    "Calculated values are for preparation only; verify against the applicable rules before official use.",
    "ગણતરી તૈયારી માટે છે; સત્તાવાર ઉપયોગ પહેલાં લાગુ નિયમો મુજબ ચકાસણી કરો.",
  ],
  // builder
  palette: ["Field types", "ફીલ્ડના પ્રકાર"],
  properties: ["Properties", "ગુણધર્મો"],
  preview: ["Live preview", "જીવંત પૂર્વાવલોકન"],
  dropHere: ["Drag field types here", "ફીલ્ડ અહીં ખેંચો"],
  selectField: ["Select a field to edit its properties", "ગુણધર્મો બદલવા ફીલ્ડ પસંદ કરો"],
  labelEn: ["Label (English)", "લેબલ (અંગ્રેજી)"],
  labelGu: ["Label (Gujarati)", "લેબલ (ગુજરાતી)"],
  fieldKey: ["Field key", "ફીલ્ડ કી"],
  required: ["Required", "ફરજિયાત"],
  readonly: ["Read-only", "ફક્ત વાંચવા"],
  width: ["Width (of 12)", "પહોળાઈ (૧૨ માંથી)"],
  source: ["Auto-fill from master", "માસ્ટરમાંથી આપમેળે ભરો"],
  sourceMode: ["Mapping mode", "મેપિંગ પ્રકાર"],
  visibleIf: ["Show only if (formula)", "ત્યારે જ બતાવો (ફોર્મ્યુલા)"],
  options: ["Options (one per line: value|English|ગુજરાતી)", "વિકલ્પો (એક લીટીમાં એક: value|English|ગુજરાતી)"],
  columns: ["Table columns", "કોષ્ટકના કૉલમ"],
  undo: ["Undo", "પૂર્વવત્"],
  redo: ["Redo", "ફરી કરો"],
  duplicate: ["Duplicate", "નકલ કરો"],
  formTitle: ["Form title", "ફોર્મનું શીર્ષક"],
  formKey: ["Form key", "ફોર્મ કી"],
  dependencies: ["Calculation order", "ગણતરીનો ક્રમ"],
  mappings: ["Data mappings", "ડેટા મેપિંગ"],
  previewEmployee: ["Preview with employee", "કર્મચારી સાથે પૂર્વાવલોકન"],
  openBuilder: ["Open in builder", "બિલ્ડરમાં ખોલો"],
  newForm: ["New form", "નવું ફોર્મ"],
  // documents
  templates: ["Templates", "ટેમ્પ્લેટ"],
  uploadTemplate: ["Upload Word template (.docx)", "વર્ડ ટેમ્પ્લેટ અપલોડ કરો (.docx)"],
  generate: ["Generate", "બનાવો"],
  generated: ["Issued documents", "જારી કરેલા દસ્તાવેજો"],
  download: ["Download", "ડાઉનલોડ"],
  exportExcel: ["Export employees to Excel", "કર્મચારીઓ એક્સેલમાં નિકાસ કરો"],
  documentNumber: ["Document number", "દસ્તાવેજ નંબર"],
  missingFields: ["Fields with no data", "માહિતી વગરના ફીલ્ડ"],
  placeholders: ["Placeholders found", "મળેલા પ્લેસહોલ્ડર"],
  // sync
  conflicts: ["Conflicts", "સંઘર્ષો"],
  noConflicts: ["No open conflicts — everything is consistent.", "કોઈ બાકી સંઘર્ષ નથી — બધું સુસંગત છે."],
  keepServer: ["Keep server version", "સર્વરની આવૃત્તિ રાખો"],
  keepDevice: ["Use device version", "ડિવાઇસની આવૃત્તિ વાપરો"],
  mergeChosen: ["Save chosen values", "પસંદ કરેલી કિંમતો સાચવો"],
  field: ["Field", "ફીલ્ડ"],
  deviceValue: ["Device", "ડિવાઇસ"],
  serverValue: ["Server", "સર્વર"],
  online: ["Online", "ઓનલાઇન"],
  offline: ["Offline", "ઓફલાઇન"],
  latestCursor: ["Server change feed position", "સર્વર ફેરફાર ક્રમ"],
  // settings
  members: ["Members", "સભ્યો"],
  role: ["Role", "ભૂમિકા"],
  sessions: ["Signed-in devices", "લૉગિન થયેલા ડિવાઇસ"],
  revoke: ["Sign out device", "ડિવાઇસ લૉગઆઉટ"],
  thisDevice: ["This device", "આ ડિવાઇસ"],
  mfa: ["Two-factor authentication", "દ્વિ-સ્તરીય પ્રમાણીકરણ"],
  enableMfa: ["Set up two-factor login", "દ્વિ-સ્તરીય લૉગિન ચાલુ કરો"],
  mfaEnabled: ["Two-factor login is on", "દ્વિ-સ્તરીય લૉગિન ચાલુ છે"],
  addMember: ["Add member", "સભ્ય ઉમેરો"],
  forbidden: ["You do not have permission for this.", "આ માટે આપને પરવાનગી નથી."],
  // pension
  pension: ["Pension", "પેન્શન"],
  retirementCalendar: ["Retirement calendar", "નિવૃત્તિ કેલેન્ડર"],
  pensionCases: ["Pension cases", "પેન્શન કેસ"],
  rulePacks: ["Rule packs", "નિયમ-સંગ્રહ"],
  startCase: ["Start pension case", "પેન્શન કેસ શરૂ કરો"],
  openCase: ["Open case", "કેસ ખોલો"],
  retirementDate: ["Retirement date", "નિવૃત્તિ તારીખ"],
  fromRule: ["calculated by rule pack", "નિયમ-સંગ્રહ મુજબ ગણતરી"],
  noRetirements: ["No one retires in this period.", "આ સમયગાળામાં કોઈ નિવૃત્ત થતું નથી."],
  inputs: ["Case inputs", "કેસની માહિતી"],
  calculation: ["Calculation", "ગણતરી"],
  parameters: ["Rule values", "નિયમની કિંમતો"],
  checklist: ["Document checklist", "દસ્તાવેજ યાદી"],
  received: ["Received", "મળ્યું"],
  requiredDoc: ["Required", "જરૂરી"],
  notRequired: ["Not required", "જરૂરી નથી"],
  missingDocs: ["documents missing", "દસ્તાવેજ ખૂટે છે"],
  override: ["Override", "હાથથી બદલો"],
  overridden: ["Overridden", "હાથથી બદલેલ"],
  removeOverride: ["Use calculated value", "ગણતરીની કિંમત વાપરો"],
  reason: ["Reason", "કારણ"],
  verify: ["Verify case", "કેસ ચકાસો"],
  verified: ["Verified", "ચકાસાયેલ"],
  reopen: ["Reopen", "ફરી ખોલો"],
  nonQualifying: ["Non-qualifying periods (service book)", "બિન-લાયક ગાળા (સેવાપોથી)"],
  reference: ["Reference", "સંદર્ભ"],
  importSample: ["Import Gujarat OPS sample (draft)", "ગુજરાત જૂની પેન્શન નમૂનો આયાત કરો (ડ્રાફ્ટ)"],
  approvePack: ["Approve rule pack", "નિયમ-સંગ્રહ મંજૂર કરો"],
  approvalNote: ["What did you verify, against which GRs?", "કયા ઠરાવો સાથે શું ચકાસ્યું?"],
  newVersion: ["New version", "નવી આવૃત્તિ"],
  retire: ["Retire", "નિવૃત્ત કરો"],
  tryPack: ["Try with an employee", "કર્મચારી સાથે અજમાવો"],
  rules: ["Formulas", "ફોર્મ્યુલા"],
  advancedJson: ["Advanced (JSON)", "અદ્યતન (JSON)"],
  draftPackWarning: [
    "Draft rule pack: it cannot be used for cases until someone with approval rights checks every value against the current rules and GRs.",
    "ડ્રાફ્ટ નિયમ-સંગ્રહ: મંજૂરીનો અધિકાર ધરાવનાર દરેક કિંમત વર્તમાન નિયમો અને ઠરાવો સાથે ચકાસે ત્યાં સુધી કેસ માટે વાપરી શકાશે નહીં.",
  ],
  noApprovedPack: [
    "No approved rule pack yet. Import the sample under Rule packs, check it, and have it approved.",
    "હજુ કોઈ મંજૂર નિયમ-સંગ્રહ નથી. નિયમ-સંગ્રહમાં નમૂનો આયાત કરો, ચકાસો અને મંજૂર કરાવો.",
  ],
  retirementType: ["Type of retirement", "નિવૃત્તિનો પ્રકાર"],
  remarks: ["Remarks", "નોંધ"],
  // leave
  leave: ["Leave", "રજા"],
  leaveApplications: ["Applications", "અરજીઓ"],
  leaveRegister: ["Leave register", "રજા રજિસ્ટર"],
  leavePolicy: ["Leave policy", "રજા નીતિ"],
  leaveAccount: ["Leave account", "રજા ખાતું"],
  leaveType: ["Leave type", "રજાનો પ્રકાર"],
  fromDate: ["From", "થી"],
  toDate: ["To", "સુધી"],
  days: ["Days", "દિવસ"],
  balance: ["Balance", "બાકી"],
  applyLeave: ["Enter leave application", "રજા અરજી નોંધો"],
  submitted: ["Pending", "બાકી નિર્ણય"],
  rejected: ["Rejected", "નામંજૂર"],
  cancelled: ["Cancelled", "રદ"],
  reject: ["Reject", "નામંજૂર કરો"],
  cancelLeave: ["Cancel leave", "રજા રદ કરો"],
  orderNumber: ["Order no.", "હુકમ નંબર"],
  openingBalance: ["Opening balance / adjustment", "શરૂઆતની બાકી / સુધારો"],
  opening: ["Opening", "શરૂઆત"],
  adjustment: ["Adjustment", "સુધારો"],
  credited: ["Credited", "જમા"],
  availed: ["Availed", "ભોગવેલ"],
  lapsed: ["Lapsed", "રદ થયેલ"],
  closing: ["Closing", "અંતે બાકી"],
  year: ["Year", "વર્ષ"],
  noBalanceKept: ["No balance kept", "બાકી રખાતી નથી"],
  importLeaveSample: ["Import Gujarat leave rules sample (draft)", "ગુજરાત રજા નિયમો નમૂનો આયાત કરો (ડ્રાફ્ટ)"],
  approvePolicy: ["Approve policy", "નીતિ મંજૂર કરો"],
  noLeavePolicy: [
    "No approved leave policy yet. Import the sample under Leave policy, check it, and approve it.",
    "હજુ કોઈ મંજૂર રજા નીતિ નથી. રજા નીતિમાં નમૂનો આયાત કરો, ચકાસો અને મંજૂર કરો.",
  ],
  postsToServiceBook: ["Entered in service book", "સેવાપોથીમાં નોંધાય"],
  nonQualifyingShort: ["Not qualifying for pension", "પેન્શન માટે લાયક નથી"],
} as const;

export type Key = keyof typeof DICT;

type Ctx = { lang: Lang; setLang: (l: Lang) => void; t: (k: Key) => string };
const LangContext = createContext<Ctx>({ lang: "gu", setLang: () => {}, t: (k) => DICT[k][1] });

export function LangProvider({ children }: { children: React.ReactNode }) {
  const [lang, setLangState] = useState<Lang>("gu");
  useEffect(() => {
    const saved = localStorage.getItem("scp.lang") as Lang | null;
    // read after mount: the static export is prerendered without localStorage
    // eslint-disable-next-line react-hooks/set-state-in-effect
    if (saved === "en" || saved === "gu") setLangState(saved);
  }, []);
  useEffect(() => {
    document.documentElement.lang = lang;
  }, [lang]);
  const setLang = useCallback((l: Lang) => {
    localStorage.setItem("scp.lang", l);
    setLangState(l);
  }, []);
  const t = useCallback((k: Key) => DICT[k][lang === "en" ? 0 : 1], [lang]);
  return <LangContext.Provider value={{ lang, setLang, t }}>{children}</LangContext.Provider>;
}

export const useI18n = () => useContext(LangContext);

/** Pick the label in the current language from objects with *_gu / *_en fields. */
export function pick(obj: Record<string, any> | null | undefined, base: string, lang: Lang): string {
  if (!obj) return "";
  return (lang === "gu" ? obj[`${base}_gu`] || obj[`${base}_en`] : obj[`${base}_en`] || obj[`${base}_gu`]) ?? "";
}
