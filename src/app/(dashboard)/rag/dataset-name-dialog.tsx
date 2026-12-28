import { useState, useEffect } from 'react';
import {
    Dialog,
    DialogContent,
    DialogDescription,
    DialogFooter,
    DialogHeader,
    DialogTitle,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import { Network, Lightbulb, BookMarked } from "lucide-react";

export type GraphProcessingMode = 'hybrid' | 'conceptual' | 'anthropological';

export interface AnthropologicalModeOptions {
    theoreticalFramework: string;
    researchQuestion?: string;
    hypothesis?: string;
}

interface DatasetNameDialogProps {
    isOpen: boolean;
    onOpenChange: (open: boolean) => void;
    onConfirm: (
        datasetName: string,
        mode: GraphProcessingMode,
        anthroOptions?: AnthropologicalModeOptions
    ) => void;
    defaultTopic?: string | null;
    documentName?: string | null;
    workspaceId?: string;
}

export function DatasetNameDialog({
    isOpen,
    onOpenChange,
    onConfirm,
    defaultTopic,
    documentName,
    workspaceId
}: DatasetNameDialogProps) {
    const [datasetName, setDatasetName] = useState("");
    const [mode, setMode] = useState<GraphProcessingMode>('hybrid');
    const [selectionType, setSelectionType] = useState<'auto' | 'custom'>('auto');
    const [theoreticalFramework, setTheoreticalFramework] = useState("");
    const [researchQuestion, setResearchQuestion] = useState("");
    const [hypothesis, setHypothesis] = useState("");

    useEffect(() => {
        if (isOpen) {
            const cleanTopic = defaultTopic ? defaultTopic.replace(/[^a-zA-Z0-9_-]/g, '_').toLowerCase() : null;

            const autoName = cleanTopic
                ? `topic_${cleanTopic}`
                : (workspaceId ? `workspace_${workspaceId}_all` : 'global_context');

            setDatasetName(autoName);
            setSelectionType('auto');
        }
    }, [isOpen, defaultTopic, workspaceId]);

    const handleConfirm = () => {
        if (mode === 'anthropological') {
            onConfirm(datasetName, mode, {
                theoreticalFramework: theoreticalFramework.trim() || 'Análisis cualitativo general',
                researchQuestion: researchQuestion.trim() || undefined,
                hypothesis: hypothesis.trim() || undefined,
            });
        } else {
            onConfirm(datasetName, mode);
        }
        onOpenChange(false);
    };

    return (
        <Dialog open={isOpen} onOpenChange={onOpenChange}>
            <DialogContent className="sm:max-w-[540px] max-h-[90vh] overflow-y-auto">
                <DialogHeader>
                    <DialogTitle>Procesar Grafo de Conocimiento</DialogTitle>
                    <DialogDescription>
                        {documentName
                            ? `Configura cómo se procesará el documento "${documentName}" para generar el grafo.`
                            : 'Configura cómo se procesarán tus documentos para generar el grafo.'}
                    </DialogDescription>
                </DialogHeader>

                <div className="grid gap-6 py-4">
                    {/* Mode Selection */}
                    <div className="space-y-3">
                        <Label className="text-base font-medium">Modo de Procesamiento</Label>
                        <RadioGroup value={mode} onValueChange={(v) => setMode(v as GraphProcessingMode)} className="grid grid-cols-1 gap-3">

                            <div className={`flex items-start space-x-3 space-y-0 rounded-md border p-3 hover:bg-accent hover:text-accent-foreground cursor-pointer ${mode === 'hybrid' ? 'border-primary bg-primary/5' : ''}`} onClick={() => setMode('hybrid')}>
                                <RadioGroupItem value="hybrid" id="hybrid" className="mt-1" />
                                <div className="grid gap-1.5 leading-none">
                                    <Label htmlFor="hybrid" className="font-semibold cursor-pointer flex items-center gap-2">
                                        <Network className="h-4 w-4 text-primary" />
                                        Modo Estándar (Híbrido)
                                        <span className="inline-flex items-center rounded-full border border-transparent bg-primary/10 px-2 py-0.5 text-xs font-semibold text-primary transition-colors focus:outline-none focus:ring-2 focus:ring-ring focus:ring-offset-2">
                                            Recomendado
                                        </span>
                                    </Label>
                                    <p className="text-sm text-muted-foreground">
                                        Extrae entidades (personas, orgs), conceptos y relaciones semánticas ricas. Ideal para navegación y búsqueda general.
                                    </p>
                                </div>
                            </div>

                            <div className={`flex items-start space-x-3 space-y-0 rounded-md border p-3 hover:bg-accent hover:text-accent-foreground cursor-pointer ${mode === 'conceptual' ? 'border-primary bg-primary/5' : ''}`} onClick={() => setMode('conceptual')}>
                                <RadioGroupItem value="conceptual" id="conceptual" className="mt-1" />
                                <div className="grid gap-1.5 leading-none">
                                    <Label htmlFor="conceptual" className="font-semibold cursor-pointer flex items-center gap-2">
                                        <Lightbulb className="h-4 w-4 text-amber-500" />
                                        Modo Conceptual (Experimental)
                                    </Label>
                                    <p className="text-sm text-muted-foreground">
                                        Enfocado en extraer citas textuales, perfiles de ideas y detectar tendencias temporales.
                                    </p>
                                </div>
                            </div>

                            <div className={`flex items-start space-x-3 space-y-0 rounded-md border p-3 hover:bg-accent hover:text-accent-foreground cursor-pointer ${mode === 'anthropological' ? 'border-indigo-500 bg-indigo-500/5' : ''}`} onClick={() => setMode('anthropological')}>
                                <RadioGroupItem value="anthropological" id="anthropological" className="mt-1" />
                                <div className="grid gap-1.5 leading-none">
                                    <Label htmlFor="anthropological" className="font-semibold cursor-pointer flex items-center gap-2">
                                        <BookMarked className="h-4 w-4 text-indigo-500" />
                                        Codificación y categorización
                                    </Label>
                                    <p className="text-sm text-muted-foreground">
                                        Codificación abierta, axial y selectiva guiada por marco teórico para construir categorías y relaciones cualitativas.
                                    </p>
                                </div>
                            </div>

                        </RadioGroup>
                    </div>

                    {/* Opciones adicionales para Codificación y categorización */}
                    {mode === 'anthropological' && (
                        <div className="space-y-3 rounded-md border border-indigo-200 dark:border-indigo-900 bg-indigo-50/40 dark:bg-indigo-950/20 p-3">
                            <div className="space-y-1.5">
                                <Label htmlFor="theoretical-framework" className="text-sm font-medium">
                                    Marco teórico / enfoque de codificación
                                </Label>
                                <Textarea
                                    id="theoretical-framework"
                                    value={theoreticalFramework}
                                    onChange={(e) => setTheoreticalFramework(e.target.value)}
                                    placeholder="Ej: Teoría fundamentada, análisis del discurso, marco conceptual de tu investigación..."
                                    rows={2}
                                />
                            </div>
                            <div className="space-y-1.5">
                                <Label htmlFor="research-question" className="text-sm font-medium">
                                    Pregunta de investigación (opcional)
                                </Label>
                                <Input
                                    id="research-question"
                                    value={researchQuestion}
                                    onChange={(e) => setResearchQuestion(e.target.value)}
                                    placeholder="Ej: ¿Cómo evolucionan las categorías principales?"
                                />
                            </div>
                            <div className="space-y-1.5">
                                <Label htmlFor="hypothesis" className="text-sm font-medium">
                                    Hipótesis (opcional)
                                </Label>
                                <Input
                                    id="hypothesis"
                                    value={hypothesis}
                                    onChange={(e) => setHypothesis(e.target.value)}
                                    placeholder="Ej: Existe relación entre X e Y..."
                                />
                            </div>
                        </div>
                    )}

                    {/* Dataset Name */}
                    <div className="space-y-3">
                        <Label className="text-base font-medium">Nombre del Dataset</Label>
                        <RadioGroup value={selectionType} onValueChange={(v: any) => setSelectionType(v)} className="space-y-2">
                            <div className="flex items-center space-x-2">
                                <RadioGroupItem value="auto" id="auto" />
                                <Label htmlFor="auto" className="cursor-pointer">
                                    Automático: <span className="font-mono text-xs bg-muted px-1 py-0.5 rounded">{defaultTopic ? `topic_${defaultTopic.replace(/[^a-zA-Z0-9_-]/g, '_').toLowerCase()}` : (workspaceId ? `workspace_${workspaceId}_all` : 'global_context')}</span>
                                </Label>
                            </div>
                            <div className="flex items-center space-x-2">
                                <RadioGroupItem value="custom" id="custom" />
                                <Label htmlFor="custom" className="cursor-pointer">Personalizado</Label>
                            </div>
                        </RadioGroup>

                        {selectionType === 'custom' && (
                            <Input
                                value={datasetName}
                                onChange={(e) => setDatasetName(e.target.value)}
                                placeholder="Ej: mi_proyecto_v1"
                                className="mt-2"
                            />
                        )}
                    </div>
                </div>

                <DialogFooter>
                    <Button variant="outline" onClick={() => onOpenChange(false)}>Cancelar</Button>
                    <Button onClick={handleConfirm}>Iniciar Procesamiento</Button>
                </DialogFooter>
            </DialogContent>
        </Dialog>
    );
}
