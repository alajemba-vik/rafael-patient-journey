// scenarios: ready-made test situations a tester starts from the scenarios page.
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, unwrap, type Schemas } from "./core/client";
import { session } from "./core/session";

export type Scenario = Schemas["ScenarioOut"];
export type ScenarioKey = Scenario["key"];

/** The scenarios on offer; empty unless the API has test scenarios turned on. No login needed. */
export function useScenarios() {
  return useQuery({
    queryKey: ["scenarios"],
    queryFn: () => unwrap(api.GET("/api/v1/scenarios")),
    staleTime: Infinity,
    retry: false,
  });
}

/** Create a run's data and log in as its account, dropping whatever a previous person loaded. */
export function useStartScenario() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (key: ScenarioKey) => unwrap(api.POST("/api/v1/scenarios/{key}/runs", { params: { path: { key } } })),
    onSuccess: ({ access_token }) => {
      session.start(access_token);
      queryClient.clear();
    },
  });
}
