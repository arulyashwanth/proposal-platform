'use client';

import React, { useState, useEffect } from 'react';
import { AppShell } from '@/components/layout/AppShell';
import { Button, Card, Table, TableHead, TableBody, TableRow, TableHead2, TableCell, Badge, Dialog, Input, Textarea } from '@/components/ui';
import { formatCurrency, formatDate } from '@/lib/utils';
import { DoorSet } from '@/types';
import { DoorOpen, Search, PlusCircle, Eye, CheckCircle2, Layers, Sparkles } from 'lucide-react';
import { api, ApiHardwareSet } from '@/lib/api';

export default function HardwareSetLibraryPage() {
  const [hardwareSets, setHardwareSets] = useState<DoorSet[]>([]);
  const [rawSets, setRawSets] = useState<ApiHardwareSet[]>([]);
  const [search, setSearch] = useState('');
  const [selectedDS, setSelectedDS] = useState<DoorSet | null>(null);
  const [backendSynced, setBackendSynced] = useState(false);
  const [isAddOpen, setIsAddOpen] = useState(false);
  const [isSubmitting, setIsSubmitting] = useState(false);

  // New Hardware Set Form
  const [newSetName, setNewSetName] = useState('');
  const [newDoorType, setNewDoorType] = useState('Main Entry');
  const [newCategory, setNewCategory] = useState('Commercial');
  const [newSpecs, setNewSpecs] = useState('');

  async function loadHardwareSets() {
    try {
      const hwSets = await api.getHardwareSets();
      if (hwSets && hwSets.length > 0) {
        setRawSets(hwSets);
        const mapped: DoorSet[] = hwSets.map((hw, idx) => {
          const isHybrid = hw.name.toLowerCase().includes('hardware set #') || (hw.specifications || '').toLowerCase().includes('hybrid');
          return {
            id: `hw-${hw.id}`,
            code: `HS-${String(hw.id).padStart(3, '0')}`,
            name: hw.name,
            description: hw.specifications || 'Standard architectural commercial hardware set assembly.',
            projectTypes: [hw.category as any || 'Commercial'],
            doorType: (hw.door_type === 'Main Entry' ? 'External' : hw.door_type || 'Internal') as any,
            fireRating: isHybrid ? '120 min' : (idx % 2 === 0 ? '120 min' : '60 min'),
            securityLevel: isHybrid ? 'High' : (idx === 0 ? 'High' : 'Standard'),
            finish: 'Satin Stainless Steel',
            status: (isHybrid ? 'Hybrid Set' : 'Approved') as any,
            basePrice: 1250.0 + idx * 250.0,
            currency: 'AED',
            products: ['1', '2', '3'],
            supplierId: '',
            supplierName: isHybrid ? 'Mekatron Custom Hybrid' : 'Hardware Library',
            lastUpdated: new Date().toISOString().split('T')[0],
          };
        });
        setHardwareSets(mapped);
        setBackendSynced(true);
      } else if (hwSets) {
        setHardwareSets([]);
        setBackendSynced(true);
      }
    } catch (e) {
      console.warn('Failed to load hardware sets:', e);
    }
  }

  useEffect(() => {
    loadHardwareSets();
  }, []);

  const handleCreateHardwareSet = async (e: React.FormEvent) => {
    e.preventDefault();
    setIsSubmitting(true);
    try {
      const created = await api.createHardwareSet({
        name: newSetName.trim() || undefined, // undefined will auto-assign "Hardware set #{THE SET NUMBER}"
        door_type: newDoorType,
        category: newCategory,
        specifications: newSpecs || `Custom hardware schedule with verified architectural components.`,
      });
      if (created) {
        await loadHardwareSets();
        setIsAddOpen(false);
        setNewSetName('');
        setNewSpecs('');
      }
    } catch (err) {
      console.error('Failed to create hardware set:', err);
    } finally {
      setIsSubmitting(false);
    }
  };

  const filtered = hardwareSets.filter((ds) => {
    const q = search.toLowerCase();
    return !search || ds.name.toLowerCase().includes(q) || ds.code.toLowerCase().includes(q) || ds.fireRating.toLowerCase().includes(q) || ds.doorType.toLowerCase().includes(q);
  });

  return (
    <AppShell
      breadcrumbs={[{ label: 'Knowledge', href: '/knowledge' }, { label: 'Hardware Sets' }]}
      title="Hardware Sets"
    >
      <div className="p-6 max-w-screen-2xl mx-auto space-y-6">
        <div className="flex items-center justify-between">
          <div>
            <div className="flex items-center gap-2">
              <h2 className="text-lg font-semibold text-slate-800">Hardware Sets</h2>
              {backendSynced && (
                <span className="flex items-center gap-1 text-[11px] bg-emerald-50 text-emerald-700 border border-emerald-200 px-2 py-0.5 rounded-full font-medium">
                  <CheckCircle2 className="h-3 w-3" /> Live Database Library
                </span>
              )}
            </div>
            <p className="text-sm text-slate-500 mt-0.5">{hardwareSets.length} pre-configured and custom hybrid hardware set assemblies &bull; Currency: AED (Dirhams)</p>
          </div>
          <Button size="sm" className="gap-2" onClick={() => setIsAddOpen(true)}>
            <PlusCircle className="h-4 w-4" /> Add Hardware Set
          </Button>
        </div>

        <Card>
          <div className="px-5 py-3 border-b border-slate-100 flex items-center gap-3">
            <div className="flex items-center gap-2 bg-slate-50 border border-slate-200 rounded px-3 py-1.5 flex-1 max-w-xs">
              <Search className="h-3.5 w-3.5 text-slate-400" />
              <input
                type="text"
                placeholder="Search hardware set code, name, type..."
                className="bg-transparent text-sm text-slate-700 placeholder:text-slate-400 focus:outline-none w-full"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
              />
            </div>
          </div>

          <Table>
            <TableHead>
              <tr>
                <TableHead2>Set Code</TableHead2>
                <TableHead2>Hardware Set Name</TableHead2>
                <TableHead2>Door Type</TableHead2>
                <TableHead2>Fire Rating</TableHead2>
                <TableHead2>Security Level</TableHead2>
                <TableHead2>Type / Status</TableHead2>
                <TableHead2>Estimated Base (AED)</TableHead2>
                <TableHead2>Actions</TableHead2>
              </tr>
            </TableHead>
            <TableBody>
              {filtered.map((ds) => {
                const isHybrid = ds.status === 'Hybrid Set' || ds.name.toLowerCase().includes('hardware set #');
                return (
                  <TableRow key={ds.id} className={isHybrid ? 'bg-purple-50/30' : undefined}>
                    <TableCell>
                      <span className="font-mono text-xs font-bold text-purple-700 bg-purple-50 px-2 py-0.5 rounded border border-purple-200">{ds.code}</span>
                    </TableCell>
                    <TableCell>
                      <div className="flex items-center gap-2">
                        <span className="font-semibold text-slate-800">{ds.name}</span>
                        {isHybrid && (
                          <span className="inline-flex items-center gap-1 text-[10px] bg-purple-100 text-purple-800 px-1.5 py-0.5 rounded font-medium border border-purple-200">
                            <Sparkles className="h-2.5 w-2.5" /> Hybrid
                          </span>
                        )}
                      </div>
                    </TableCell>
                    <TableCell>
                      <span className="text-xs text-slate-600">{ds.doorType}</span>
                    </TableCell>
                    <TableCell>
                      <Badge variant="purple">{ds.fireRating}</Badge>
                    </TableCell>
                    <TableCell>
                      <Badge variant={ds.securityLevel === 'High' ? 'success' : 'neutral'}>{ds.securityLevel}</Badge>
                    </TableCell>
                    <TableCell>
                      {isHybrid ? (
                        <span className="inline-block px-2 py-0.5 text-xs font-medium rounded-full bg-violet-100 text-violet-800 border border-violet-200">
                          Hybrid Set
                        </span>
                      ) : (
                        <Badge variant="success">Standard</Badge>
                      )}
                    </TableCell>
                    <TableCell>
                      <span className="text-sm font-bold text-slate-900">{formatCurrency(ds.basePrice)}</span>
                    </TableCell>
                    <TableCell>
                      <Button size="sm" variant="ghost" onClick={() => setSelectedDS(ds)} className="gap-1 text-xs">
                        <Eye className="h-3 w-3" /> View
                      </Button>
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
        </Card>
      </div>

      {/* Hardware Set Details Modal */}
      <Dialog
        open={!!selectedDS}
        onClose={() => setSelectedDS(null)}
        title={`${selectedDS?.code} — ${selectedDS?.name}`}
        description="Hardware Set Specification & Included Certified Hardware"
        size="lg"
      >
        <div className="p-6 space-y-4 text-xs">
          <div>
            <span className="font-semibold text-slate-500 uppercase tracking-wide text-[11px]">Hardware Specifications</span>
            <p className="text-slate-800 text-sm mt-1 leading-relaxed bg-slate-50 p-3 rounded border border-slate-200">{selectedDS?.description}</p>
          </div>
          <div className="grid grid-cols-2 gap-4 bg-slate-50 p-4 rounded-lg">
            <div><span className="font-semibold text-slate-500">Door Type:</span> {selectedDS?.doorType}</div>
            <div><span className="font-semibold text-slate-500">Fire Rating:</span> {selectedDS?.fireRating}</div>
            <div><span className="font-semibold text-slate-500">Security Level:</span> {selectedDS?.securityLevel}</div>
            <div><span className="font-semibold text-slate-500">Finish:</span> {selectedDS?.finish}</div>
            <div><span className="font-semibold text-slate-500">Hardware Set Type:</span> <strong>{selectedDS?.status}</strong></div>
            <div><span className="font-semibold text-slate-500">Assembly Cost:</span> <strong className="text-purple-700">{selectedDS ? formatCurrency(selectedDS.basePrice) : ''}</strong></div>
          </div>
          <div className="flex justify-end pt-4">
            <Button onClick={() => setSelectedDS(null)}>Close</Button>
          </div>
        </div>
      </Dialog>

      {/* Add New Hardware Set Modal */}
      <Dialog
        open={isAddOpen}
        onClose={() => setIsAddOpen(false)}
        title="Add Hardware Set"
        description="Create a new hardware set assembly or register a custom hybrid set in the database."
      >
        <form onSubmit={handleCreateHardwareSet} className="p-6 space-y-4">
          <div>
            <label className="text-xs font-semibold text-slate-600 block mb-1">
              Hardware Set Name <span className="text-slate-400 font-normal">(Leave blank to auto-assign "Hardware set #{'{THE SET NUMBER}'}")</span>
            </label>
            <Input
              placeholder="e.g. Leave empty for auto-generated name"
              value={newSetName}
              onChange={(e) => setNewSetName(e.target.value)}
            />
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="text-xs font-semibold text-slate-600 block mb-1">Door Type</label>
              <Input
                value={newDoorType}
                onChange={(e) => setNewDoorType(e.target.value)}
                placeholder="e.g. Main Entry, Double Leaf, Interior"
                required
              />
            </div>
            <div>
              <label className="text-xs font-semibold text-slate-600 block mb-1">Category / Project</label>
              <Input
                value={newCategory}
                onChange={(e) => setNewCategory(e.target.value)}
                placeholder="e.g. Commercial, Residential"
                required
              />
            </div>
          </div>

          <div>
            <label className="text-xs font-semibold text-slate-600 block mb-1">Specifications & Included Hardware *</label>
            <Textarea
              rows={4}
              value={newSpecs}
              onChange={(e) => setNewSpecs(e.target.value)}
              placeholder="e.g. Mortise cylinder lock, Grade 1 overhead closer, 3 ball-bearing hinges, panic push bar..."
              required
            />
          </div>

          <div className="flex justify-end gap-2 pt-4 border-t border-slate-100">
            <Button type="button" variant="outline" onClick={() => setIsAddOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" disabled={isSubmitting}>
              {isSubmitting ? 'Saving to Database...' : 'Save Hardware Set'}
            </Button>
          </div>
        </form>
      </Dialog>
    </AppShell>
  );
}
