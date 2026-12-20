"use client";

import React, { useCallback, useEffect, useState } from 'react';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { toast } from 'sonner';
import apiClient from '@/lib/api';
import { CheckCircle2, Clock, Inbox, Mail, RefreshCw, Send, XCircle } from 'lucide-react';

interface BetaRequestItem {
  id: string;
  nombre: string;
  organizacion: string;
  email: string;
  categoria: string;
  mensaje: string;
  dark_social_source?: string;
  utm_source?: string;
  utm_medium?: string;
  utm_campaign?: string;
  referrer?: string;
  status: 'pending' | 'approved' | 'rejected' | string;
  admin_notes?: string | null;
  reviewed_at?: string | null;
  invitation_status?: string | null;
  invitation_expires_at?: string | null;
  email_status?: string | null;
  email_sent_at?: string | null;
  email_error?: string | null;
  created_at: string;
}

interface BetaRequestListResponse {
  items: BetaRequestItem[];
  total: number;
  page: number;
  limit: number;
  counts: Record<string, number>;
  email_configured: boolean;
  missing_email_config: string[];
}

interface BetaRequestActionResponse {
  ok: boolean;
  id: string;
  status: string;
  email_status?: string | null;
  email_error?: string | null;
  email_sent?: boolean | null;
  message: string;
}

const STATUS_LABEL: Record<string, string> = {
  pending: 'Pendiente',
  approved: 'Aprobada',
  rejected: 'Rechazada',
};

const EMAIL_STATUS_LABEL: Record<string, string> = {
  pending: 'Pendiente',
  sent: 'Enviado',
  failed: 'Falló',
};

function formatDate(value?: string | null) {
  if (!value) return '—';
  const d = new Date(value);
  return Number.isNaN(d.getTime()) ? '—' : d.toLocaleString('es-CL');
}

function statusVariant(status: string): 'default' | 'secondary' | 'destructive' | 'outline' {
  if (status === 'pending') return 'default';
  if (status === 'approved') return 'secondary';
  if (status === 'rejected') return 'destructive';
  return 'outline';
}

export const BetaRequestsAdminPanel: React.FC = () => {
  const [data, setData] = useState<BetaRequestListResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [statusFilter, setStatusFilter] = useState<string>('pending');
  const [processingId, setProcessingId] = useState<string | null>(null);
  const [selected, setSelected] = useState<BetaRequestItem | null>(null);
  const [rejectNotes, setRejectNotes] = useState('');

  const fetchRequests = useCallback(async (filter: string = statusFilter) => {
    try {
      setLoading(true);
      const params: Record<string, string | number> = { page: 1, limit: 50 };
      if (filter) params.status = filter;
      const res = await apiClient.get<BetaRequestListResponse>('/api/admin/beta-requests', { params });
      setData(res.data);
    } catch (err: any) {
      console.error('Error fetching beta requests:', err);
      toast.error(err?.response?.data?.detail || 'No se pudieron cargar las solicitudes beta.');
    } finally {
      setLoading(false);
    }
  }, [statusFilter]);

  useEffect(() => {
    fetchRequests(statusFilter);
  }, [fetchRequests, statusFilter]);

  const openDetail = (lead: BetaRequestItem) => {
    setSelected(lead);
    setRejectNotes(lead.admin_notes || '');
  };

  const handleApprove = async (lead: BetaRequestItem) => {
    if (!confirm(`¿Aprobar la solicitud de ${lead.nombre} (${lead.email}) y enviar la invitación por correo?`)) return;
    setProcessingId(lead.id);
    try {
      const res = await apiClient.post<BetaRequestActionResponse>(`/api/admin/beta-requests/${lead.id}/approve`);
      if (res.data.email_sent) {
        toast.success(res.data.message || 'Solicitud aprobada. Invitación enviada.');
      } else {
        toast.warning(res.data.message || 'Solicitud aprobada, pero el correo falló. Usa Reenviar.');
      }
      setSelected(null);
      await fetchRequests(statusFilter);
    } catch (err: any) {
      console.error('Error approving beta request:', err);
      toast.error(err?.response?.data?.detail || 'No se pudo aprobar la solicitud.');
    } finally {
      setProcessingId(null);
    }
  };

  const handleReject = async (lead: BetaRequestItem) => {
    if (!confirm(`¿Rechazar la solicitud de ${lead.nombre} (${lead.email})?`)) return;
    setProcessingId(lead.id);
    try {
      await apiClient.post(`/api/admin/beta-requests/${lead.id}/reject`, {
        admin_notes: rejectNotes.trim() || undefined,
      });
      toast.success('Solicitud rechazada.');
      setSelected(null);
      setRejectNotes('');
      await fetchRequests(statusFilter);
    } catch (err: any) {
      console.error('Error rejecting beta request:', err);
      toast.error(err?.response?.data?.detail || 'No se pudo rechazar la solicitud.');
    } finally {
      setProcessingId(null);
    }
  };

  const handleResend = async (lead: BetaRequestItem) => {
    if (!confirm(`¿Reenviar la invitación a ${lead.email}? El código anterior quedará invalidado.`)) return;
    setProcessingId(lead.id);
    try {
      const res = await apiClient.post<BetaRequestActionResponse>(`/api/admin/beta-requests/${lead.id}/resend`);
      if (res.data.ok) {
        toast.success(res.data.message || 'Invitación reenviada.');
      } else {
        toast.error(res.data.message || 'No se pudo reenviar el correo.');
      }
      setSelected(null);
      await fetchRequests(statusFilter);
    } catch (err: any) {
      console.error('Error resending beta request:', err);
      toast.error(err?.response?.data?.detail || 'No se pudo reenviar la invitación.');
    } finally {
      setProcessingId(null);
    }
  };

  const items = data?.items || [];
  const counts = data?.counts || {};

  return (
    <div className="space-y-6">
      <Card>
        <CardHeader>
          <div className="flex items-center justify-between gap-3 flex-wrap">
            <div>
              <CardTitle className="flex items-center gap-2">
                <Inbox className="h-5 w-5 text-primary" />
                Solicitudes Beta
              </CardTitle>
              <CardDescription>
                Revisa las postulaciones recibidas desde la landing. Al aprobar se emite un código de invitación
                de un solo uso y se envía por correo junto con el enlace de registro.
              </CardDescription>
            </div>
            <Button type="button" variant="outline" size="sm" onClick={() => fetchRequests(statusFilter)} disabled={loading}>
              <RefreshCw className={`h-4 w-4 mr-2 ${loading ? 'animate-spin' : ''}`} />
              Actualizar
            </Button>
          </div>
        </CardHeader>
        <CardContent className="space-y-4">
          {data && !data.email_configured && (
            <div className="rounded-lg border border-amber-500/40 bg-amber-500/10 p-3 text-sm" role="alert">
              <strong>Correo transaccional no configurado.</strong> No se puede aprobar solicitudes hasta definir en el
              backend: <code className="font-mono text-xs">{data.missing_email_config.join(', ')}</code>.
            </div>
          )}

          <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
            <div className="rounded-lg border p-3">
              <div className="text-xs text-muted-foreground flex items-center gap-1"><Clock className="h-3.5 w-3.5" /> Pendientes</div>
              <div className="text-2xl font-bold">{counts.pending ?? 0}</div>
            </div>
            <div className="rounded-lg border p-3">
              <div className="text-xs text-muted-foreground flex items-center gap-1"><CheckCircle2 className="h-3.5 w-3.5" /> Aprobadas</div>
              <div className="text-2xl font-bold">{counts.approved ?? 0}</div>
            </div>
            <div className="rounded-lg border p-3">
              <div className="text-xs text-muted-foreground flex items-center gap-1"><XCircle className="h-3.5 w-3.5" /> Rechazadas</div>
              <div className="text-2xl font-bold">{counts.rejected ?? 0}</div>
            </div>
            <div className="rounded-lg border p-3">
              <div className="text-xs text-muted-foreground">Total</div>
              <div className="text-2xl font-bold">{data?.total ?? 0}</div>
            </div>
          </div>

          <div className="flex flex-wrap gap-2">
            {[
              { key: 'pending', label: 'Pendientes' },
              { key: 'approved', label: 'Aprobadas' },
              { key: 'rejected', label: 'Rechazadas' },
              { key: '', label: 'Todas' },
            ].map((f) => (
              <Button
                key={f.key || 'all'}
                type="button"
                size="sm"
                variant={statusFilter === f.key ? 'default' : 'outline'}
                onClick={() => setStatusFilter(f.key)}
              >
                {f.label}
              </Button>
            ))}
          </div>

          {loading ? (
            <p className="text-sm text-muted-foreground">Cargando solicitudes…</p>
          ) : items.length === 0 ? (
            <p className="text-sm text-muted-foreground">No hay solicitudes en este filtro.</p>
          ) : (
            <div className="overflow-x-auto">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Fecha</TableHead>
                    <TableHead>Postulante</TableHead>
                    <TableHead>Organización</TableHead>
                    <TableHead>Categoría</TableHead>
                    <TableHead>Estado</TableHead>
                    <TableHead>Correo</TableHead>
                    <TableHead className="text-right">Acciones</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {items.map((lead) => (
                    <TableRow key={lead.id}>
                      <TableCell className="whitespace-nowrap">{formatDate(lead.created_at)}</TableCell>
                      <TableCell>
                        <div className="font-medium">{lead.nombre}</div>
                        <div className="text-xs text-muted-foreground">{lead.email}</div>
                      </TableCell>
                      <TableCell>{lead.organizacion || '—'}</TableCell>
                      <TableCell className="text-xs">{lead.categoria}</TableCell>
                      <TableCell>
                        <Badge variant={statusVariant(lead.status)}>{STATUS_LABEL[lead.status] || lead.status}</Badge>
                        {lead.invitation_status && (
                          <div className="text-[11px] text-muted-foreground mt-1">
                            Invitación: {lead.invitation_status}
                          </div>
                        )}
                      </TableCell>
                      <TableCell>
                        {lead.email_status ? (
                          <Badge variant={lead.email_status === 'sent' ? 'secondary' : lead.email_status === 'failed' ? 'destructive' : 'outline'}>
                            {EMAIL_STATUS_LABEL[lead.email_status] || lead.email_status}
                          </Badge>
                        ) : (
                          <span className="text-xs text-muted-foreground">—</span>
                        )}
                      </TableCell>
                      <TableCell className="text-right">
                        <div className="flex justify-end gap-1 flex-wrap">
                          <Button type="button" variant="ghost" size="sm" onClick={() => openDetail(lead)}>
                            Ver
                          </Button>
                          {lead.status === 'pending' && (
                            <>
                              <Button
                                type="button"
                                size="sm"
                                disabled={processingId === lead.id || !data?.email_configured}
                                onClick={() => handleApprove(lead)}
                              >
                                <Send className="h-3.5 w-3.5 mr-1" />
                                Aprobar
                              </Button>
                              <Button
                                type="button"
                                variant="ghost"
                                size="sm"
                                className="text-red-500 hover:text-red-700"
                                disabled={processingId === lead.id}
                                onClick={() => openDetail(lead)}
                              >
                                Rechazar
                              </Button>
                            </>
                          )}
                          {lead.status === 'approved' && (
                            <Button
                              type="button"
                              variant="outline"
                              size="sm"
                              disabled={processingId === lead.id || !data?.email_configured || lead.invitation_status === 'used'}
                              onClick={() => handleResend(lead)}
                            >
                              <Mail className="h-3.5 w-3.5 mr-1" />
                              Reenviar
                            </Button>
                          )}
                        </div>
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          )}
        </CardContent>
      </Card>

      <Dialog open={!!selected} onOpenChange={(open) => { if (!open) setSelected(null); }}>
        <DialogContent className="max-w-lg">
          {selected && (
            <>
              <DialogHeader>
                <DialogTitle>Solicitud de {selected.nombre}</DialogTitle>
                <DialogDescription>{selected.email}</DialogDescription>
              </DialogHeader>
              <div className="space-y-3 text-sm max-h-[60vh] overflow-y-auto pr-1">
                <div className="grid grid-cols-2 gap-2">
                  <div><span className="text-muted-foreground">Organización:</span> {selected.organizacion || '—'}</div>
                  <div><span className="text-muted-foreground">Categoría:</span> {selected.categoria}</div>
                  <div><span className="text-muted-foreground">Recibida:</span> {formatDate(selected.created_at)}</div>
                  <div><span className="text-muted-foreground">Estado:</span> {STATUS_LABEL[selected.status] || selected.status}</div>
                  {selected.dark_social_source && (
                    <div><span className="text-muted-foreground">Fuente:</span> {selected.dark_social_source}</div>
                  )}
                  {selected.utm_source && (
                    <div><span className="text-muted-foreground">UTM:</span> {selected.utm_source} / {selected.utm_medium || '—'} / {selected.utm_campaign || '—'}</div>
                  )}
                </div>
                <div>
                  <div className="text-muted-foreground mb-1">Mensaje / caso de uso</div>
                  <div className="rounded-md border p-2 whitespace-pre-wrap">{selected.mensaje || '—'}</div>
                </div>
                {selected.invitation_status && (
                  <div className="text-xs text-muted-foreground">
                    Invitación: {selected.invitation_status}
                    {selected.invitation_expires_at ? ` · vence ${formatDate(selected.invitation_expires_at)}` : ''}
                  </div>
                )}
                {selected.email_status === 'failed' && (
                  <div className="rounded-md border border-red-500/40 bg-red-500/10 p-2 text-xs">
                    Falló el último envío de correo{selected.email_error ? ` (${selected.email_error})` : ''}. Usa «Reenviar»
                    para emitir un código nuevo y reintentar.
                  </div>
                )}
                {selected.status === 'pending' && (
                  <div className="space-y-1">
                    <label htmlFor="beta-reject-notes" className="text-xs font-medium">
                      Nota interna (opcional, solo visible para administradores)
                    </label>
                    <textarea
                      id="beta-reject-notes"
                      rows={3}
                      value={rejectNotes}
                      onChange={(e) => setRejectNotes(e.target.value)}
                      className="w-full rounded-md border bg-background px-2 py-1.5 text-sm"
                      placeholder="Motivo interno del rechazo o contexto de la revisión"
                    />
                  </div>
                )}
                {selected.admin_notes && selected.status !== 'pending' && (
                  <div>
                    <div className="text-muted-foreground mb-1">Nota interna</div>
                    <div className="rounded-md border p-2 whitespace-pre-wrap text-xs">{selected.admin_notes}</div>
                  </div>
                )}
              </div>
              <DialogFooter className="flex flex-wrap gap-2">
                {selected.status === 'pending' && (
                  <>
                    <Button
                      type="button"
                      variant="ghost"
                      className="text-red-500 hover:text-red-700"
                      disabled={processingId === selected.id}
                      onClick={() => handleReject(selected)}
                    >
                      <XCircle className="h-4 w-4 mr-1" />
                      Rechazar
                    </Button>
                    <Button
                      type="button"
                      disabled={processingId === selected.id || !data?.email_configured}
                      onClick={() => handleApprove(selected)}
                    >
                      <Send className="h-4 w-4 mr-1" />
                      {processingId === selected.id ? 'Procesando…' : 'Aprobar y enviar correo'}
                    </Button>
                  </>
                )}
                {selected.status === 'approved' && (
                  <Button
                    type="button"
                    variant="outline"
                    disabled={processingId === selected.id || !data?.email_configured || selected.invitation_status === 'used'}
                    onClick={() => handleResend(selected)}
                  >
                    <Mail className="h-4 w-4 mr-1" />
                    Reenviar invitación
                  </Button>
                )}
              </DialogFooter>
            </>
          )}
        </DialogContent>
      </Dialog>
    </div>
  );
};
