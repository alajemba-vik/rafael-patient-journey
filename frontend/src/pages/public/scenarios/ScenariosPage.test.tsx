import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { session } from "../../../api/core/session";
import { paths } from "../../../app/paths";
import { ScenariosPage } from "./ScenariosPage";

function renderPage() {
  const router = createMemoryRouter(
    [
      { path: "/scenarios", element: <ScenariosPage /> },
      { path: paths.reception.board, element: <p>Tableau de l’accueil</p> },
    ],
    { initialEntries: ["/scenarios"] },
  );
  render(
    <QueryClientProvider client={new QueryClient()}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
}

function apiReplies(replies: Record<string, () => Response>) {
  vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
    const { pathname } = new URL((input as Request).url);
    return Promise.resolve(replies[pathname]());
  });
}

describe("ScenariosPage", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    session.end();
  });

  it("says so when test scenarios are turned off", async () => {
    apiReplies({ "/api/v1/scenarios": () => Response.json([]) });
    renderPage();

    expect(await screen.findByText("Les scénarios de test sont désactivés.")).toBeInTheDocument();
  });

  it("starts a scenario, logs the tester in and opens its first screen", async () => {
    apiReplies({
      "/api/v1/scenarios": () => Response.json([{ key: "reception_day", role: "secretary" }]),
      "/api/v1/scenarios/reception_day/runs": () =>
        Response.json(
          { access_token: "run-tok", token_type: "bearer", role: "secretary", code: "3F2A1B" },
          { status: 201 },
        ),
    });
    renderPage();

    await userEvent.click(await screen.findByRole("button", { name: "Démarrer : Une journée à l’accueil" }));

    expect(await screen.findByText("Tableau de l’accueil")).toBeInTheDocument();
    expect(session.getToken()).toBe("run-tok");
  });

  it("says so when a scenario cannot be started", async () => {
    apiReplies({
      "/api/v1/scenarios": () => Response.json([{ key: "reception_day", role: "secretary" }]),
      "/api/v1/scenarios/reception_day/runs": () => Response.json({ detail: "off" }, { status: 403 }),
    });
    renderPage();

    await userEvent.click(await screen.findByRole("button", { name: "Démarrer : Une journée à l’accueil" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Le scénario n’a pas pu démarrer");
    expect(session.getToken()).toBeNull();
  });
});
