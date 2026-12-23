import { createContext, type ReactNode, useCallback, useContext, useEffect, useMemo, useState } from "react";
import { type ApiClient, errorMessage } from "../api/client";
import type { EnterpriseRecord } from "../api/types";

const ApiContext = createContext<ApiClient | null>(null);

export function useApi(): ApiClient {
  const v = useContext(ApiContext);
  if (!v) throw new Error("useApi must be used within AppProviders");
  return v;
}

interface EnterpriseValue {
  enterprises: EnterpriseRecord[];
  active: EnterpriseRecord | null;
  loading: boolean;
  error: string | null;
  refresh: () => Promise<void>;
}

const EnterpriseContext = createContext<EnterpriseValue | null>(null);

export function useEnterprises(): EnterpriseValue {
  const v = useContext(EnterpriseContext);
  if (!v) throw new Error("useEnterprises must be used within AppProviders");
  return v;
}

function EnterpriseProvider({ children }: { children: ReactNode }) {
  const api = useApi();
  const [enterprises, setEnterprises] = useState<EnterpriseRecord[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    setLoading(true);
    try {
      setEnterprises(await api.listEnterprises());
      setError(null);
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setLoading(false);
    }
  }, [api]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const value = useMemo<EnterpriseValue>(
    () => ({ enterprises, active: enterprises.find((e) => e.is_active) ?? null, loading, error, refresh }),
    [enterprises, loading, error, refresh],
  );
  return <EnterpriseContext.Provider value={value}>{children}</EnterpriseContext.Provider>;
}

export function AppProviders({ client, children }: { client: ApiClient; children: ReactNode }) {
  return (
    <ApiContext.Provider value={client}>
      <EnterpriseProvider>{children}</EnterpriseProvider>
    </ApiContext.Provider>
  );
}
