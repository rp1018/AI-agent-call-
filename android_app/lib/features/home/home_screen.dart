import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:intl/intl.dart';

import '../../app/theme.dart';
import '../../core/network/api_models.dart';
import '../call_state/call_controller.dart';
import '../approvals/approval_sheet.dart';
import '../settings/settings_screen.dart';

class HomeScreen extends ConsumerStatefulWidget {
  const HomeScreen({super.key});

  @override
  ConsumerState<HomeScreen> createState() => _HomeScreenState();
}

class _HomeScreenState extends ConsumerState<HomeScreen> {
  int _tabIndex = 0;

  @override
  Widget build(BuildContext context) {
    final pages = const [_DashboardTab(), SettingsScreen()];

    return Scaffold(
      backgroundColor: AppTheme.background,
      body: pages[_tabIndex],
      bottomNavigationBar: NavigationBar(
        backgroundColor: AppTheme.surface,
        indicatorColor: AppTheme.accent.withValues(alpha: 0.2),
        selectedIndex: _tabIndex,
        onDestinationSelected: (i) => setState(() => _tabIndex = i),
        destinations: const [
          NavigationDestination(
            icon: Icon(Icons.phone_outlined),
            selectedIcon: Icon(Icons.phone),
            label: 'Call',
          ),
          NavigationDestination(
            icon: Icon(Icons.settings_outlined),
            selectedIcon: Icon(Icons.settings),
            label: 'Settings',
          ),
        ],
      ),
    );
  }
}

class _DashboardTab extends ConsumerWidget {
  const _DashboardTab();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final state = ref.watch(appControllerProvider);
    final controller = ref.read(appControllerProvider.notifier);
    final config = state.config;
    final configured = config != null && config.isConfigured;
    final bridgeState = state.bridges.isEmpty
        ? 'disconnected'
        : state.bridges.first.connectionState;
    final bridgeStateLabel = switch (bridgeState) {
      'connected' => 'Connected',
      'connecting' => 'Connecting',
      'reconnecting' => 'Reconnecting',
      'antigravity_unavailable' => 'Antigravity unavailable',
      'error' => 'Error',
      _ => 'Disconnected',
    };

    return SafeArea(
      child: RefreshIndicator(
        onRefresh: controller.refreshStatus,
        child: ListView(
          padding: const EdgeInsets.all(20),
          children: [
            Row(
              children: [
                const Icon(
                  Icons.graphic_eq_rounded,
                  color: AppTheme.accent,
                  size: 24,
                ),
                const SizedBox(width: 10),
                const Text(
                  'RP CALL',
                  style: TextStyle(
                    color: AppTheme.textPrimary,
                    fontSize: 22,
                    fontWeight: FontWeight.w700,
                    letterSpacing: 0.5,
                  ),
                ),
                const Spacer(),
                IconButton(
                  tooltip: 'Refresh status',
                  onPressed: state.isBusy ? null : controller.refreshStatus,
                  icon: const Icon(
                    Icons.refresh,
                    color: AppTheme.textSecondary,
                  ),
                ),
              ],
            ),
            const SizedBox(height: 4),
            const Text(
              'Direct voice link to Antigravity on your Windows PC.',
              style: TextStyle(color: AppTheme.textSecondary, fontSize: 13),
            ),
            const SizedBox(height: 20),
            if (state.errorBanner != null) ...[
              _Banner(
                color: AppTheme.danger,
                message: state.errorBanner!,
                onDismiss: controller.clearBanners,
              ),
              const SizedBox(height: 14),
            ],
            if (state.statusBanner != null) ...[
              _Banner(
                color: AppTheme.success,
                message: state.statusBanner!,
                onDismiss: controller.clearBanners,
              ),
              const SizedBox(height: 14),
            ],
            Card(
              child: Padding(
                padding: const EdgeInsets.all(16),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    const Text(
                      'System Status',
                      style: TextStyle(
                        color: AppTheme.textPrimary,
                        fontSize: 15,
                        fontWeight: FontWeight.w600,
                      ),
                    ),
                    const SizedBox(height: 12),
                    _StatusRow(
                      label: 'Backend',
                      value: !configured
                          ? 'Not configured'
                          : (state.backendHealthy
                                ? 'Connected'
                                : 'Unreachable'),
                      ok: configured && state.backendHealthy,
                    ),
                    const SizedBox(height: 8),
                    _StatusRow(
                      label: 'PC Bridge',
                      value: bridgeStateLabel,
                      ok: bridgeState == 'connected',
                    ),
                    const SizedBox(height: 8),
                    _StatusRow(
                      label: 'Antigravity Agent',
                      value: state.antigravityReady
                          ? 'Ready (ACP)'
                          : 'Unavailable',
                      ok: state.antigravityReady,
                    ),
                    if (state.bridges.isNotEmpty &&
                        (state.bridges.first.statusDetail ?? '')
                            .isNotEmpty) ...[
                      const SizedBox(height: 6),
                      Text(
                        state.bridges.first.statusDetail!,
                        style: const TextStyle(
                          color: AppTheme.textSecondary,
                          fontSize: 11,
                        ),
                      ),
                    ],
                    const SizedBox(height: 8),
                    _StatusRow(
                      label: 'Microphone',
                      value: state.micGranted ? 'Granted' : 'Permission needed',
                      ok: state.micGranted,
                    ),
                  ],
                ),
              ),
            ),
            const SizedBox(height: 18),
            Row(
              children: [
                const Text(
                  'Approvals',
                  style: TextStyle(
                    color: AppTheme.textPrimary,
                    fontSize: 15,
                    fontWeight: FontWeight.w600,
                  ),
                ),
                const Spacer(),
                IconButton(
                  tooltip: 'Refresh approvals',
                  onPressed: controller.refreshApprovals,
                  icon: const Icon(Icons.refresh, size: 18),
                ),
              ],
            ),
            if (state.approvals.isEmpty)
              const Card(
                child: Padding(
                  padding: EdgeInsets.all(14),
                  child: Text(
                    'No approval requests.',
                    style: TextStyle(
                      color: AppTheme.textSecondary,
                      fontSize: 13,
                    ),
                  ),
                ),
              )
            else
              ...state.approvals
                  .take(20)
                  .map(
                    (approval) => Padding(
                      padding: const EdgeInsets.only(bottom: 10),
                      child: ApprovalCard(
                        approval: approval,
                        isBusy: state.approvalInFlightIds.contains(
                          approval.approvalId,
                        ),
                        onApprove: () => controller.decideApproval(
                          approvalId: approval.approvalId,
                          decision: 'approve',
                        ),
                        onReject: () => controller.decideApproval(
                          approvalId: approval.approvalId,
                          decision: 'reject',
                        ),
                      ),
                    ),
                  ),
            const SizedBox(height: 20),
            ElevatedButton.icon(
              onPressed: state.isBusy ? null : () => controller.startCall(),
              icon: state.isBusy
                  ? const SizedBox(
                      width: 18,
                      height: 18,
                      child: CircularProgressIndicator(
                        strokeWidth: 2,
                        color: Colors.white,
                      ),
                    )
                  : const Icon(Icons.call_rounded),
              label: Text(state.isBusy ? 'Connecting…' : 'Call Antigravity'),
            ),
            if (!state.micGranted) ...[
              const SizedBox(height: 10),
              OutlinedButton.icon(
                onPressed: controller.requestMicPermission,
                icon: const Icon(Icons.mic_none_rounded, size: 18),
                label: const Text('Grant Microphone Permission'),
                style: OutlinedButton.styleFrom(
                  foregroundColor: AppTheme.textPrimary,
                  side: const BorderSide(color: AppTheme.border),
                  minimumSize: const Size.fromHeight(46),
                  shape: RoundedRectangleBorder(
                    borderRadius: BorderRadius.circular(12),
                  ),
                ),
              ),
            ],
            const SizedBox(height: 24),
            Row(
              children: [
                const Text(
                  'Recent Calls',
                  style: TextStyle(
                    color: AppTheme.textPrimary,
                    fontSize: 15,
                    fontWeight: FontWeight.w600,
                  ),
                ),
                const Spacer(),
                if (state.history.isNotEmpty)
                  TextButton(
                    onPressed: controller.clearHistory,
                    child: const Text(
                      'Clear',
                      style: TextStyle(
                        color: AppTheme.textSecondary,
                        fontSize: 12,
                      ),
                    ),
                  ),
              ],
            ),
            const SizedBox(height: 8),
            if (state.history.isEmpty)
              const Card(
                child: Padding(
                  padding: EdgeInsets.all(16),
                  child: Text(
                    'No calls yet. Tap "Call Antigravity" to start your first voice session.',
                    style: TextStyle(
                      color: AppTheme.textSecondary,
                      fontSize: 13,
                    ),
                  ),
                ),
              )
            else
              ...state.history.take(10).map((entry) {
                final timeLabel = DateFormat('MMM d, HH:mm')
                    .format(entry.timestamp.toLocal());
                final dur = entry.durationSeconds != null
                    ? ' • ${entry.durationSeconds}s'
                    : '';
                return Card(
                  margin: const EdgeInsets.only(bottom: 8),
                  child: ListTile(
                    leading: Icon(
                      entry.status == CallStatus.failed
                          ? Icons.call_missed_rounded
                          : Icons.call_made_rounded,
                      color: entry.status == CallStatus.failed
                          ? AppTheme.danger
                          : AppTheme.accent,
                    ),
                    title: Text(
                      entry.bridgeId,
                      style: const TextStyle(
                        color: AppTheme.textPrimary,
                        fontSize: 14,
                        fontWeight: FontWeight.w500,
                      ),
                    ),
                    subtitle: Text(
                      '$timeLabel$dur',
                      style: const TextStyle(
                        color: AppTheme.textSecondary,
                        fontSize: 12,
                      ),
                    ),
                    trailing: Text(
                      entry.status.name.toUpperCase(),
                      style: const TextStyle(
                        color: AppTheme.textSecondary,
                        fontSize: 11,
                        fontWeight: FontWeight.w600,
                      ),
                    ),
                  ),
                );
              }),
          ],
        ),
      ),
    );
  }
}

class _StatusRow extends StatelessWidget {
  final String label;
  final String value;
  final bool ok;

  const _StatusRow({
    required this.label,
    required this.value,
    required this.ok,
  });

  @override
  Widget build(BuildContext context) {
    return Row(
      children: [
        Container(
          width: 8,
          height: 8,
          decoration: BoxDecoration(
            color: ok ? AppTheme.success : AppTheme.textSecondary,
            shape: BoxShape.circle,
          ),
        ),
        const SizedBox(width: 10),
        Text(
          label,
          style: const TextStyle(color: AppTheme.textSecondary, fontSize: 13),
        ),
        const Spacer(),
        Text(
          value,
          style: TextStyle(
            color: ok ? AppTheme.textPrimary : AppTheme.textSecondary,
            fontSize: 13,
            fontWeight: FontWeight.w500,
          ),
        ),
      ],
    );
  }
}

class _Banner extends StatelessWidget {
  final Color color;
  final String message;
  final VoidCallback onDismiss;

  const _Banner({
    required this.color,
    required this.message,
    required this.onDismiss,
  });

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
      decoration: BoxDecoration(
        color: color.withValues(alpha: 0.12),
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: color.withValues(alpha: 0.5)),
      ),
      child: Row(
        children: [
          Expanded(
            child: Text(message, style: TextStyle(color: color, fontSize: 13)),
          ),
          IconButton(
            onPressed: onDismiss,
            icon: Icon(Icons.close, size: 16, color: color),
            padding: EdgeInsets.zero,
            constraints: const BoxConstraints(),
          ),
        ],
      ),
    );
  }
}
