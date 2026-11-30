import { createBrowserRouter, type RouteObject } from "react-router";

import { RouteError } from "../components/feedback/RouteError";
import { AppShell } from "../components/layout/AppShell";
import { RequireAuth, RoleHome } from "../components/layout/RequireAuth";
import { FaqPage } from "../pages/public/faq/FaqPage";
import { LoginPage } from "../pages/public/login/LoginPage";
import { ScenariosPage } from "../pages/public/scenarios/ScenariosPage";
import { NotFoundPage } from "../pages/public/not_found/NotFoundPage";
import { paths, PATIENT_ID_PARAM } from "./paths";

/** A page in its own download, fetched the first time someone opens it. */
function page(path: string, load: () => Promise<{ Component: React.ComponentType }>): RouteObject {
  return { path, lazy: load };
}

// Paths come from paths.ts. Child paths are absolute (React Router accepts that when they
// start with the parent's path), so each address is written exactly once.
export const router = createBrowserRouter([
  {
    element: <AppShell />,
    errorElement: <RouteError />,
    children: [
      { path: paths.login, element: <LoginPage /> },
      { path: paths.faq, element: <FaqPage /> },
      { path: paths.scenarios, element: <ScenariosPage /> },
      {
        element: <RequireAuth />,
        children: [
          { path: paths.home, element: <RoleHome /> },
          page(paths.notifications, () => import("../pages/shared/notifications/NotificationsPage")),
        ],
      },
      {
        element: <RequireAuth roles={["secretary", "professional", "coordinator"]} />,
        children: [page(paths.tasks, () => import("../pages/shared/tasks/TasksPage"))],
      },
      {
        element: <RequireAuth roles={["patient"]} />,
        children: [
          page(paths.patient.home, () => import("../pages/patient/home/PatientHomePage")),
          page(paths.patient.appointments, () => import("../pages/patient/appointments/PatientAppointmentsPage")),
          page(paths.patient.pathway, () => import("../pages/patient/pathway/PatientPathwayPage")),
          page(paths.patient.questionnaires, () => import("../pages/patient/questionnaires/PatientQuestionnairesPage")),
          page(paths.patient.messages, () => import("../pages/patient/messages/PatientMessagesPage")),
        ],
      },
      {
        element: <RequireAuth roles={["professional", "coordinator"]} />,
        children: [
          page(paths.pro.home, () => import("../pages/professional/home/StaffHomePage")),
          page(paths.pro.schedule, () => import("../pages/professional/schedule/SchedulePage")),
          page(paths.pro.patients, () => import("../pages/professional/patients/PatientsPage")),
          page(paths.pro.patient(PATIENT_ID_PARAM), () => import("../pages/professional/patients/PatientFilePage")),
          page(paths.pro.report(PATIENT_ID_PARAM), () => import("../pages/professional/patients/PatientReportPage")),
          page(paths.pro.dashboard, () => import("../pages/professional/dashboard/DashboardPage")),
          page(paths.pro.groups, () => import("../pages/professional/groups/GroupSessionsPage")),
        ],
      },
      {
        element: <RequireAuth roles={["coordinator"]} />,
        children: [
          page(paths.pro.pathways, () => import("../pages/professional/pathways/LedPathwaysPage")),
          page(paths.pro.needs, () => import("../pages/professional/needs/NeedsPage")),
          page(paths.pro.planning, () => import("../pages/professional/planning/PlanningPage")),
        ],
      },
      {
        element: <RequireAuth roles={["secretary"]} />,
        children: [
          page(paths.reception.board, () => import("../pages/reception/board/ReceptionBoardPage")),
          page(paths.reception.patients, () => import("../pages/reception/patients/ReceptionPatientsPage")),
          page(paths.reception.callBacks, () => import("../pages/reception/call_backs/CallBacksPage")),
          page(paths.reception.planning, () => import("../pages/reception/planning/ReceptionPlanningPage")),
          // The same page practitioners use: reception plans and fills classes too.
          page(paths.reception.groups, () => import("../pages/professional/groups/GroupSessionsPage")),
          page(
            paths.reception.patient(PATIENT_ID_PARAM),
            () => import("../pages/reception/patients/ReceptionPatientPage"),
          ),
        ],
      },
      {
        element: <RequireAuth roles={["admin"]} />,
        children: [
          page(paths.admin.accounts, () => import("../pages/admin/users/AccountsPage")),
          page(paths.admin.faq, () => import("../pages/admin/faq/FaqAdminPage")),
          page(paths.admin.audit, () => import("../pages/admin/audit/AuditPage")),
          // The same de-identified dashboard care staff see.
          page(paths.admin.dashboard, () => import("../pages/professional/dashboard/DashboardPage")),
        ],
      },
      { path: "*", element: <NotFoundPage /> },
    ],
  },
]);
