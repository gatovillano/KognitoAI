// src/context/AuthContext.tsx
import React, { createContext, useState, useContext, useEffect } from 'react';
import { storage } from '../utils/storage';
import api, { loadApiUrl, getApiUrl, setApiUrl, DEFAULT_API_URL } from '../api/config';
import { jwtDecode } from 'jwt-decode';

interface AuthContextData {
    signed: boolean;
    user: any | null;
    loading: boolean;
    isDarkMode: boolean;
    serverUrl: string;
    updateServerUrl(url: string): Promise<string>;
    signIn(email: string, pass: string): Promise<void>;
    requestCode(identifier: string): Promise<void>;
    verifyCode(identifier: string, code: string): Promise<void>;
    signOut(): void;
    toggleTheme(): void;
}

const AuthContext = createContext<AuthContextData>({} as AuthContextData);

export const AuthProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
    const [user, setUser] = useState<any | null>(null);
    const [loading, setLoading] = useState(true);
    const [isDarkMode, setIsDarkMode] = useState(true);
    const [serverUrl, setServerUrl] = useState<string>(DEFAULT_API_URL);

    // Al iniciar la app, cargar URL de instancia, token y tema
    useEffect(() => {
        async function loadStorageData() {
            try {
                const [loadedUrl, storagedToken, storagedTheme] = await Promise.all([
                    loadApiUrl(),
                    storage.getItem('userToken'),
                    storage.getItem('theme')
                ]);
                setServerUrl(loadedUrl);

                if (storagedToken) {
                    try {
                        const payload: any = jwtDecode(storagedToken);
                        const expiresAt = payload.exp * 1000;
                        const hoursUntilExpiry = (expiresAt - Date.now()) / (1000 * 60 * 60);

                        if (hoursUntilExpiry <= 0) {
                            // Token ya expirado — limpiar y mostrar login
                            await storage.deleteItem('userToken');
                        } else if (hoursUntilExpiry < 24) {
                            // Token expira en menos de 24h — refrescar proactivamente
                            try {
                                const refreshResponse = await api.post('/auth/refresh-token');
                                const newToken = refreshResponse.data.access_token;
                                await storage.setItem('userToken', newToken);
                                const newPayload: any = jwtDecode(newToken);
                                setUser({ token: newToken, id: newPayload.sub });
                            } catch {
                                // Refresh falló pero el token aún es válido, usarlo
                                setUser({ token: storagedToken, id: payload.sub });
                            }
                        } else {
                            // Token válido con tiempo suficiente
                            setUser({ token: storagedToken, id: payload.sub });
                        }
                    } catch {
                        // No se pudo decodificar, intentar usar el token tal cual
                        setUser({ token: storagedToken });
                    }
                }

                if (storagedTheme) {
                    setIsDarkMode(storagedTheme === 'dark');
                }
            } catch (e) {
                console.error('Error loading storage data', e);
            } finally {
                setLoading(false);
            }
        }
        loadStorageData();
    }, []);

    // Refrescar el token cada hora para mantener la sesión indefinidamente activa
    useEffect(() => {
        if (!user) return;

        const refreshInterval = setInterval(async () => {
            try {
                const currentToken = await storage.getItem('userToken');
                if (!currentToken) {
                    // El interceptor eliminó el token → sesión terminada
                    setUser(null);
                    return;
                }

                const refreshResponse = await api.post('/auth/refresh-token');
                const newToken = refreshResponse.data.access_token;
                await storage.setItem('userToken', newToken);
                const newPayload: any = jwtDecode(newToken);
                setUser((prev: any) => ({ ...prev, token: newToken, id: newPayload.sub }));
            } catch {
                // Si el token ya no existe en SecureStore, cerrar sesión
                const tokenStillExists = await storage.getItem('userToken');
                if (!tokenStillExists) {
                    setUser(null);
                }
            }
        }, 60 * 60 * 1000); // cada hora

        return () => clearInterval(refreshInterval);
    }, [!!user]);

    const toggleTheme = async () => {
        const newMode = !isDarkMode;
        setIsDarkMode(newMode);
        await storage.setItem('theme', newMode ? 'dark' : 'light');
    };

    async function updateServerUrl(url: string) {
        const previous = getApiUrl();
        const normalized = await setApiUrl(url);
        setServerUrl(normalized);
        // Si cambia la instancia, la sesión actual no pertenece a ese servidor
        if (normalized !== previous) {
            const currentToken = await storage.getItem('userToken');
            if (currentToken) {
                await storage.deleteItem('userToken');
            }
            setUser(null);
        }
        return normalized;
    }

    async function signIn(email: string, password: string) {
        const response = await api.post('/auth/login', { email, password });
        const { access_token } = response.data;
        const payload: any = jwtDecode(access_token);
        setUser({ token: access_token, id: payload.sub });
        await storage.setItem('userToken', access_token);
    }

    async function requestCode(identifier: string) {
        await api.post('/auth/request-code', { identifier });
    }

    async function verifyCode(identifier: string, code: string) {
        const response = await api.post('/auth/verify-code', { identifier, code });
        const { access_token } = response.data;
        const payload: any = jwtDecode(access_token);
        setUser({ token: access_token, id: payload.sub });
        await storage.setItem('userToken', access_token);
    }

    function signOut() {
        storage.deleteItem('userToken').then(() => {
            setUser(null);
        });
    }

    return (
        <AuthContext.Provider value={{
            signed: !!user,
            user,
            loading,
            isDarkMode,
            serverUrl,
            updateServerUrl,
            signIn,
            requestCode,
            verifyCode,
            signOut,
            toggleTheme
        }}>
            {children}
        </AuthContext.Provider>
    );
};

export function useAuth() {
    return useContext(AuthContext);
}
