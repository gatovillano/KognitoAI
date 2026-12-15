"use client";

import React, { useCallback, useEffect, useState } from 'react';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Badge } from '@/components/ui/badge';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { toast } from 'sonner';
import apiClient from '@/lib/api';
import { Check, Copy, KeyRound, MailPlus, RefreshCw, ShieldAlert, Trash2 } from 'lucide-react';

interface InvitationListItem {
  id: string;
  email: string;
  status: 'pending' | 'used' | 'revoked' | 'expired' | string;
  created_at?: string | null;
  expires_at: string;
  used_at?: string | null;
  revoked_at?: string | null;
  created_by?: string | null;
}

interface CreatedInvitation {
  id: string;
  email: string;
  invite_token: string;
  expires_at: string;
}

const STATUS_LABEL: Record<string, string> = {
  pending: 'Pendiente',
  used: 'Usada',
  revoked: 'Revocada',
  expired: 'Expirada',
};

function formatDate(value?: string | null) {
  if (!value) return '—';
  const d = new Date(value);
  return Number.isNaN(d.getTime()) ? '—' : d.toLocaleString('es-CL');
}

function statusVariant(status: string): 'default' | 'secondary' | 'destructive' | 'outline' {
  if (status === 'pending') return 'default';
  if (status === 'used') return 'secondary';
  if (status === 'revoked' || status === 'expired') return 'destructive';
  return 'outline';
}

export const InvitationsAdminPanel: React.FC = () => {
  const [invitations, setInvitations] = useState<InvitationListItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [email, setEmail] = useState('');
  const [creating, setCreating] = useState(false);
  const [created, setCreated] = useState<CreatedInvitation | null>(null);
  const [copied, setCopied] = useState(false);
  const [revokingId, setRevokingId] = useState<string | null>(null);

  const fetchInvitations = useCallback(async () => {
    try {
      setLoading(true);
      const res = await apiClient.get<InvitationListItem[]>('/api/admin/invitations');
      setInvitations(Array.isArray(res.data) ? res.data : []);
    } catch (err: any) {
      console.error('Error fetching invitations:', err);
      toast.error('No se pudieron cargar las invitaciones. ¿Tienes permisos de administrador?');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchInvitations();
  }, [fetchInvitations]);

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    const cleanEmail = email.trim().toLowerCase();
    if (!cleanEmail || !cleanEmail.includes('@')) {
      toast.error('Ingresa un correo válido para la invitación.');
      return;
    }
    setCreating(true);
    setCopied(false);
    try {
      const res = await apiClient.post<CreatedInvitation>('/api/admin/invitations', { email: cleanEmail });
      setCreated(res.data);
      setEmail('');
      toast.success('Invitación creada. Copia el código ahora: solo se muestra una vez.');
      fetchInvitations();
    } catch (err: any) {
      console.error('Error creating invitation:', err);
      toast.error(err?.response?.data?.detail || 'No se pudo crear la invitación.');
    } finally {
      setCreating(false);
    }
  };

  const handleCopy = async () => {
    if (!created?.invite_token) return;
    try {
      await navigator.clipboard.writeText(created.invite_token);
      setCopied(true);
      toast.success('Código copiado al portapapeles.');
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      toast.error('No se pudo copiar automáticamente. Selecciona el código y cópialo manualmente.');
    }
  };

  const handleRevoke = async (invitation: InvitationListItem) => {
    if (!confirm(`¿Revocar la invitación para ${invitation.email}? Ya no podrá registrarse con ese código.`)) return;
    setRevokingId(invitation.id);
    try {
      await apiClient.delete(`/api/admin/invitations/${invitation.id}`);
      toast.success('Invitación revocada.');
      fetchInvitations();
    } catch (err: any) {
      console.error('Error revoking invitation:', err);
      toast.error(err?.response?.data?.detail || 'No se pudo revocar la invitación.');
    } finally {
      setRevokingId(null);
    }
  };

  const registerUrl = typeof window !== 'undefined' ? `${window.location.origin}/register` : '/register';

  return (
    <div className="space-y-6">
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <KeyRound className="h-5 w-5 text-primary" />
            Claves de invitación beta
          </CardTitle>
          <CardDescription>
            Crea un código de un solo uso por correo. La persona se registra en{' '}
            <code className="bg-muted px-1 py-0.5 rounded text-xs">{registerUrl}</code> con ese mismo correo y el código,
            antes de 7 días. El código se muestra una sola vez: cópialo y envíalo por un canal seguro.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <form onSubmit={handleCreate} className="flex flex-col sm:flex-row gap-3 sm:items-end">
            <div className="space-y-2 flex-1">
              <Label htmlFor="invitation-email">Correo de la persona invitada</Label>
              <Input
                id="invitation-email"
                type="email"
                required
                autoComplete="off"
                placeholder="nombre@correo.cl"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
              />
            </div>
            <Button type="submit" disabled={creating || !email.trim()}>
              <MailPlus className="h-4 w-4 mr-2" />
              {creating ? 'Creando…' : 'Crear invitación'}
            </Button>
          </form>

          {created && (
            <div className="rounded-lg border border-amber-500/40 bg-amber-500/10 p-4 space-y-3" role="alert">
              <p className="text-sm font-semibold flex items-center gap-2">
                <ShieldAlert className="h-4 w-4 text-amber-600" />
                Código creado para {created.email} — cópialo ahora, no volverá a mostrarse
              </p>
              <div className="flex flex-col sm:flex-row gap-2 sm:items-center">
                <code className="flex-1 break-all rounded-md bg-background px-3 py-2 font-mono text-sm select-all">
                  {created.invite_token}
                </code>
                <Button type="button" variant="outline" onClick={handleCopy}>
                  {copied ? <Check className="h-4 w-4 mr-2" /> : <Copy className="h-4 w-4 mr-2" />}
                  {copied ? 'Copiado' : 'Copiar código'}
                </Button>
              </div>
              <p className="text-xs text-muted-foreground">
                Expira el {formatDate(created.expires_at)}. En el registro debe usar exactamente el correo{' '}
                <strong>{created.email}</strong> y pegar este código en “Código de invitación”.
              </p>
            </div>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <div className="flex items-center justify-between gap-3">
            <div>
              <CardTitle>Invitaciones creadas</CardTitle>
              <CardDescription>Los códigos nunca se listan aquí: solo correo, estado y fechas.</CardDescription>
            </div>
            <Button type="button" variant="outline" size="sm" onClick={fetchInvitations} disabled={loading}>
              <RefreshCw className={`h-4 w-4 mr-2 ${loading ? 'animate-spin' : ''}`} />
              Actualizar
            </Button>
          </div>
        </CardHeader>
        <CardContent>
          {loading ? (
            <p className="text-sm text-muted-foreground">Cargando invitaciones…</p>
          ) : invitations.length === 0 ? (
            <p className="text-sm text-muted-foreground">Aún no hay invitaciones creadas.</p>
          ) : (
            <div className="overflow-x-auto">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Correo</TableHead>
                    <TableHead>Estado</TableHead>
                    <TableHead>Creada</TableHead>
                    <TableHead>Expira</TableHead>
                    <TableHead className="text-right">Acción</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {invitations.map((inv) => (
                    <TableRow key={inv.id}>
                      <TableCell className="font-medium">{inv.email}</TableCell>
                      <TableCell>
                        <Badge variant={statusVariant(inv.status)}>{STATUS_LABEL[inv.status] || inv.status}</Badge>
                      </TableCell>
                      <TableCell>{formatDate(inv.created_at)}</TableCell>
                      <TableCell>{formatDate(inv.expires_at)}</TableCell>
                      <TableCell className="text-right">
                        {inv.status === 'pending' ? (
                          <Button
                            type="button"
                            variant="ghost"
                            size="sm"
                            className="text-red-500 hover:text-red-700"
                            disabled={revokingId === inv.id}
                            onClick={() => handleRevoke(inv)}
                          >
                            <Trash2 className="h-4 w-4 mr-1" />
                            {revokingId === inv.id ? 'Revocando…' : 'Revocar'}
                          </Button>
                        ) : (
                          <span className="text-xs text-muted-foreground">—</span>
                        )}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
};
