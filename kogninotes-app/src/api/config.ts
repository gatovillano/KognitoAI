// src/api/config.ts
import axios from 'axios';
import { storage } from '../utils/storage';

export const DEFAULT_API_URL = 'https://apibase.cuerpolibre.cl/api';
const SERVER_URL_KEY = 'serverUrl';

let currentApiUrl = DEFAULT_API_URL;

/**
 * Normaliza la URL de la instancia.
 * Acepta formatos como:
 * - https://apibase.cuerpolibre.cl
 * - https://apibase.cuerpolibre.cl/
 * - https://apibase.cuerpolibre.cl/api
 * - apibase.cuerpolibre.cl
 */
export const normalizeApiUrl = (input: string): string => {
    let url = (input || '').trim();
    if (!url) return DEFAULT_API_URL;

    // Añadir esquema si falta
    if (!/^https?:\/\//i.test(url)) {
        url = `https://${url}`;
    }

    // Quitar slashes finales
    url = url.replace(/\/+$/, '');

    // Asegurar sufijo /api (el backend lo espera como prefijo base)
    if (!/\/api$/i.test(url)) {
        url = `${url}/api`;
    }

    return url;
};

export const getApiUrl = (): string => currentApiUrl;

export const setApiUrl = async (url: string): Promise<string> => {
    const normalized = normalizeApiUrl(url);
    currentApiUrl = normalized;
    api.defaults.baseURL = normalized;
    await storage.setItem(SERVER_URL_KEY, normalized);
    return normalized;
};

export const loadApiUrl = async (): Promise<string> => {
    try {
        const saved = await storage.getItem(SERVER_URL_KEY);
        currentApiUrl = saved ? normalizeApiUrl(saved) : DEFAULT_API_URL;
    } catch {
        currentApiUrl = DEFAULT_API_URL;
    }
    api.defaults.baseURL = currentApiUrl;
    return currentApiUrl;
};

const api = axios.create({
    baseURL: currentApiUrl,
    headers: {
        'Content-Type': 'application/json',
    },
});

// Interceptor para añadir el token a las peticiones
api.interceptors.request.use(async (config) => {
    // Asegurar baseURL actualizada (por si se cargó después de crear la instancia)
    config.baseURL = currentApiUrl;
    const token = await storage.getItem('userToken');
    if (token) {
        config.headers.Authorization = `Bearer ${token}`;
    }
    return config;
});

// Interceptor de respuesta: refresca el token automáticamente si expira (401)
let isRefreshing = false;
let refreshSubscribers: ((token: string) => void)[] = [];

const onTokenRefreshed = (newToken: string) => {
    refreshSubscribers.forEach((callback) => callback(newToken));
    refreshSubscribers = [];
};

const addRefreshSubscriber = (callback: (token: string) => void) => {
    refreshSubscribers.push(callback);
};

api.interceptors.response.use(
    (response) => response,
    async (error) => {
        const originalRequest = error.config;

        // Si el error es 401 y no es el propio endpoint de refresh (evitar bucle)
        if (
            error.response?.status === 401 &&
            !originalRequest._retry &&
            !originalRequest.url?.includes('/auth/refresh-token') &&
            !originalRequest.url?.includes('/auth/login') &&
            !originalRequest.url?.includes('/auth/verify-code')
        ) {
            originalRequest._retry = true;

            if (isRefreshing) {
                // Si ya hay un refresh en curso, esperar a que termine
                return new Promise((resolve) => {
                    addRefreshSubscriber((newToken: string) => {
                        originalRequest.headers.Authorization = `Bearer ${newToken}`;
                        resolve(api(originalRequest));
                    });
                });
            }

            isRefreshing = true;

            try {
                const currentToken = await storage.getItem('userToken');
                if (!currentToken) throw new Error('No hay token almacenado');

                // Llamar al endpoint de refresh con el token actual
                const refreshResponse = await axios.post(
                    `${getApiUrl()}/auth/refresh-token`,
                    {},
                    { headers: { Authorization: `Bearer ${currentToken}` } }
                );

                const newToken = refreshResponse.data.access_token;
                await storage.setItem('userToken', newToken);

                isRefreshing = false;
                onTokenRefreshed(newToken);

                // Reintentar la petición original con el nuevo token
                originalRequest.headers.Authorization = `Bearer ${newToken}`;
                return api(originalRequest);
            } catch (refreshError) {
                // Si el refresh falla, limpiar token y forzar logout
                isRefreshing = false;
                refreshSubscribers = [];
                await storage.deleteItem('userToken');
                return Promise.reject(refreshError);
            }
        }

        return Promise.reject(error);
    }
);

export default api;
