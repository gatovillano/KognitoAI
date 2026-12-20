'use client';

import React, { useCallback, useEffect, useState } from 'react';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Badge } from '@/components/ui/badge';
import {
  Crown,
  Layers,
  Loader2,
  Share2,
  Trash2,
  UserPlus,
  Users,
} from 'lucide-react';
import { toast } from 'sonner';
import apiClient from '@/lib/api';
import { BoardroomCompany, CompanySharesOverview } from './types';

interface ShareCompanyModalProps {
  open: boolean;
  onClose: () => void;
  company: BoardroomCompany | null;
  onSharesChanged?: () => void;
}

const ROLE_LABELS: Record<string, string> = {
  owner: 'Propietario',
  editor: 'Editor',
  viewer: 'Lector',
};

export const ShareCompanyModal: React.FC<ShareCompanyModalProps> = ({
  open,
  onClose,
  company,
  onSharesChanged,
}) => {
  const [overview, setOverview] = useState<CompanySharesOverview | null>(null);
  const [loading, setLoading] = useState(false);
  const [identifier, setIdentifier] = useState('');
  const [role, setRole] = useState<'editor' | 'viewer'>('editor');
  const [submitting, setSubmitting] = useState(false);
  const [busyAccountId, setBusyAccountId] = useState<string | null>(null);

  const loadShares = useCallback(async () => {
    if (!company?.id) return;
    setLoading(true);
    try {
      const resp = await apiClient.get<CompanySharesOverview>(
        `/api/kogniboard/companies/${company.id}/shares`
      );
      setOverview(resp.data);
    } catch (err: any) {
      console.error('Error cargando permisos del equipo:', err);
      toast.error(err?.response?.data?.detail || 'No se pudieron cargar los permisos del equipo.');
    } finally {
      setLoading(false);
    }
  }, [company?.id]);

  useEffect(() => {
    if (open && company?.id) {
      loadShares();
    } else if (!open) {
      setIdentifier('');
      setRole('editor');
    }
  }, [open, company?.id, loadShares]);

  const handleInvite = async (e?: React.FormEvent) => {
    if (e) e.preventDefault();
    if (!company?.id) return;
    const trimmed = identifier.trim();
    if (!trimmed) {
      toast.warning('Ingresa el email o nombre de usuario a invitar.');
      return;
    }
    setSubmitting(true);
    try {
      await apiClient.post(`/api/kogniboard/companies/${company.id}/shares`, {
        identifier: trimmed,
        role,
      });
      toast.success(`Equipo compartido con ${trimmed} (${ROLE_LABELS[role] || role}).`);
      setIdentifier('');
      await loadShares();
      onSharesChanged?.();
    } catch (err: any) {
      console.error('Error compartiendo equipo:', err);
      toast.error(err?.response?.data?.detail || 'No se pudo compartir el equipo.');
    } finally {
      setSubmitting(false);
    }
  };

  const handleRoleChange = async (targetAccountId: string, newRole: 'editor' | 'viewer') => {
    if (!company?.id) return;
    setBusyAccountId(targetAccountId);
    try {
      await apiClient.put(
        `/api/kogniboard/companies/${company.id}/shares/${targetAccountId}`,
        { role: newRole }
      );
      toast.success('Rol actualizado.');
      await loadShares();
      onSharesChanged?.();
    } catch (err: any) {
      console.error('Error actualizando rol:', err);
      toast.error(err?.response?.data?.detail || 'No se pudo actualizar el rol.');
    } finally {
      setBusyAccountId(null);
    }
  };

  const handleRevoke = async (targetAccountId: string, label: string) => {
    if (!company?.id) return;
    setBusyAccountId(targetAccountId);
    try {
      await apiClient.delete(
        `/api/kogniboard/companies/${company.id}/shares/${targetAccountId}`
      );
      toast.success(`Acceso directo revocado para ${label}.`);
      await loadShares();
      onSharesChanged?.();
    } catch (err: any) {
      console.error('Error revocando acceso:', err);
      toast.error(err?.response?.data?.detail || 'No se pudo revocar el acceso.');
    } finally {
      setBusyAccountId(null);
    }
  };

  const formatUserLabel = (item: {
    name?: string | null;
    email?: string | null;
    username?: string | null;
    account_id: string;
  }) => {
    if (item.name && item.email) return `${item.name} (${item.email})`;
    return item.email || item.username || item.name || item.account_id;
  };

  return (
    <Dialog open={open} onOpenChange={(next) => !next && onClose()}>
      <DialogContent className="sm:max-w-[580px] max-h-[85vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <Share2 className="h-4 w-4 text-primary" />
            Compartir equipo: {company?.name || ''}
          </DialogTitle>
          <DialogDescription>
            Invita usuarios directamente o vincula el equipo a un workspace compartido para dar acceso automático a sus miembros.
          </DialogDescription>
        </DialogHeader>

        {loading && !overview ? (
          <div className="flex items-center justify-center py-10 text-muted-foreground gap-2 text-sm">
            <Loader2 className="h-4 w-4 animate-spin" />
            Cargando permisos...
          </div>
        ) : overview ? (
          <div className="space-y-5 py-2">
            {/* Propietario */}
            <div className="flex items-center justify-between rounded-lg border border-border/70 bg-muted/30 px-3 py-2.5 text-xs">
              <div className="flex items-center gap-2 min-w-0">
                <Crown className="h-4 w-4 text-primary shrink-0" />
                <div className="min-w-0">
                  <div className="font-medium text-foreground truncate">
                    {overview.owner_name || overview.owner_email || 'Propietario'}
                  </div>
                  {overview.owner_email && overview.owner_name && (
                    <div className="text-[11px] text-muted-foreground truncate">
                      {overview.owner_email}
                    </div>
                  )}
                </div>
              </div>
              <Badge variant="secondary" className="text-[11px] shrink-0">
                Propietario
              </Badge>
            </div>

            {/* Formulario de invitación directa */}
            {overview.can_manage_shares && (
              <form onSubmit={handleInvite} className="space-y-2">
                <label className="text-xs font-medium text-foreground flex items-center gap-1.5">
                  <UserPlus className="h-3.5 w-3.5 text-primary" />
                  Compartir directamente con un usuario
                </label>
                <div className="flex flex-col sm:flex-row items-stretch sm:items-center gap-2">
                  <Input
                    value={identifier}
                    onChange={(e) => setIdentifier(e.target.value)}
                    placeholder="Email o nombre de usuario"
                    className="flex-1 h-9 text-sm"
                    disabled={submitting}
                  />
                  <select
                    value={role}
                    onChange={(e) => setRole(e.target.value as 'editor' | 'viewer')}
                    disabled={submitting}
                    className="h-9 rounded-md border border-border bg-background px-2.5 text-xs sm:w-[120px]"
                  >
                    <option value="editor">Editor</option>
                    <option value="viewer">Lector</option>
                  </select>
                  <Button
                    type="submit"
                    size="sm"
                    disabled={submitting || !identifier.trim()}
                    className="h-9 gap-1.5 shrink-0"
                  >
                    {submitting ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <Share2 className="h-3.5 w-3.5" />
                    )}
                    Compartir
                  </Button>
                </div>
                <p className="text-[11px] text-muted-foreground">
                  <strong>Editor</strong> puede usar, editar y compartir el equipo.{' '}
                  <strong>Lector</strong> puede chatear y hacer videollamadas con los agentes sin modificar la configuración.
                </p>
              </form>
            )}

            {/* Lista de usuarios compartidos directamente */}
            <div className="space-y-2">
              <div className="flex items-center justify-between">
                <h4 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground flex items-center gap-1.5">
                  <Users className="h-3.5 w-3.5" />
                  Acceso directo ({overview.direct_shares.length})
                </h4>
              </div>
              {overview.direct_shares.length === 0 ? (
                <div className="rounded-lg border border-dashed border-border/70 px-3 py-4 text-center text-xs text-muted-foreground">
                  Aún no has compartido este equipo directamente con otros usuarios.
                </div>
              ) : (
                <div className="divide-y divide-border/60 rounded-lg border border-border/70">
                  {overview.direct_shares.map((item) => {
                    const label = formatUserLabel(item);
                    const isBusy = busyAccountId === item.account_id;
                    return (
                      <div
                        key={item.account_id}
                        className="flex items-center justify-between gap-2 px-3 py-2 text-xs"
                      >
                        <div className="min-w-0 flex-1">
                          <div className="font-medium text-foreground truncate">
                            {item.name || item.username || item.email || item.account_id}
                          </div>
                          {item.email && (item.name || item.username) && (
                            <div className="text-[11px] text-muted-foreground truncate">
                              {item.email}
                            </div>
                          )}
                        </div>
                        <div className="flex items-center gap-1.5 shrink-0">
                          {overview.can_manage_shares ? (
                            <>
                              <select
                                value={item.role}
                                disabled={isBusy}
                                onChange={(e) =>
                                  handleRoleChange(
                                    item.account_id,
                                    e.target.value as 'editor' | 'viewer'
                                  )
                                }
                                className="h-7 rounded-md border border-border bg-background px-2 text-xs"
                              >
                                <option value="editor">Editor</option>
                                <option value="viewer">Lector</option>
                              </select>
                              <Button
                                type="button"
                                variant="ghost"
                                size="icon"
                                disabled={isBusy}
                                onClick={() => handleRevoke(item.account_id, label)}
                                className="h-7 w-7 text-muted-foreground hover:text-destructive"
                                title="Revocar acceso"
                              >
                                {isBusy ? (
                                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                                ) : (
                                  <Trash2 className="h-3.5 w-3.5" />
                                )}
                              </Button>
                            </>
                          ) : (
                            <Badge variant="outline" className="text-[11px]">
                              {ROLE_LABELS[item.role] || item.role}
                            </Badge>
                          )}
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>

            {/* Acceso heredado desde Workspace */}
            <div className="space-y-2">
              <div className="flex items-center justify-between gap-2">
                <h4 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground flex items-center gap-1.5">
                  <Layers className="h-3.5 w-3.5 text-primary" />
                  Acceso heredado por Workspace
                </h4>
                {overview.workspace_name && (
                  <Badge variant="outline" className="text-[11px] font-normal">
                    {overview.workspace_name}
                  </Badge>
                )}
              </div>

              {!overview.workspace_id ? (
                <div className="rounded-lg border border-dashed border-border/70 px-3 py-3 text-xs text-muted-foreground">
                  Este equipo está en modo <strong>Global</strong>. Si lo vinculas a un workspace compartido desde el selector de Workspace, todos los miembros de ese workspace tendrán acceso automático al equipo.
                </div>
              ) : overview.workspace_members.length === 0 ? (
                <div className="rounded-lg border border-dashed border-border/70 px-3 py-3 text-xs text-muted-foreground">
                  El workspace <strong>{overview.workspace_name || 'vinculado'}</strong> no tiene otros usuarios compartidos aún. Cuando compartas ese workspace, sus miembros verán este equipo automáticamente.
                </div>
              ) : (
                <div className="divide-y divide-border/60 rounded-lg border border-border/70">
                  {overview.workspace_members.map((member) => (
                    <div
                      key={member.account_id}
                      className="flex items-center justify-between gap-2 px-3 py-2 text-xs"
                    >
                      <div className="min-w-0 flex-1">
                        <div className="font-medium text-foreground truncate">
                          {member.name || member.username || member.email || member.account_id}
                        </div>
                        {member.email && (member.name || member.username) && (
                          <div className="text-[11px] text-muted-foreground truncate">
                            {member.email}
                          </div>
                        )}
                      </div>
                      <div className="flex items-center gap-1.5 shrink-0">
                        <Badge variant="secondary" className="text-[10px]">
                          Workspace: {ROLE_LABELS[member.workspace_role] || member.workspace_role}
                        </Badge>
                        <Badge variant="outline" className="text-[10px]">
                          Equipo: {ROLE_LABELS[member.effective_role] || member.effective_role}
                        </Badge>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        ) : null}
      </DialogContent>
    </Dialog>
  );
};
