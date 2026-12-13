import 'package:flutter/material.dart';

import '../../app/theme.dart';
import '../../core/network/api_models.dart';

class ApprovalCard extends StatelessWidget {
  final ApprovalRequestRecord approval;
  final bool isBusy;
  final VoidCallback onApprove;
  final VoidCallback onReject;

  const ApprovalCard({
    super.key,
    required this.approval,
    required this.isBusy,
    required this.onApprove,
    required this.onReject,
  });

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(
        color: AppTheme.surface,
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: AppTheme.warning.withValues(alpha: 0.7)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        mainAxisSize: MainAxisSize.min,
        children: [
          if (approval.status == ApprovalStatus.pending)
            Row(
              children: [
                const Icon(
                  Icons.shield_outlined,
                  color: AppTheme.warning,
                  size: 18,
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: Text(
                    'Approval Required • ${approval.toolName.isNotEmpty ? approval.toolName : approval.kind}',
                    style: const TextStyle(
                      color: AppTheme.warning,
                      fontSize: 12,
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                ),
              ],
            ),
          if (approval.status != ApprovalStatus.pending)
            Text(
              'Status: ${approval.status.name.toUpperCase()}',
              style: const TextStyle(
                color: AppTheme.textSecondary,
                fontSize: 12,
              ),
            ),
          const SizedBox(height: 8),
          Text(
            approval.title,
            style: const TextStyle(
              color: AppTheme.textPrimary,
              fontSize: 15,
              fontWeight: FontWeight.w600,
            ),
          ),
          if (approval.explanation.isNotEmpty) ...[
            const SizedBox(height: 6),
            Text(
              approval.explanation,
              style: const TextStyle(
                color: AppTheme.textSecondary,
                fontSize: 12,
              ),
            ),
          ],
          const SizedBox(height: 6),
          Text(
            'Risk: ${approval.riskLevel.toUpperCase()}  •  Expires ${approval.expiresAt.toLocal()}',
            style: TextStyle(
              color: approval.riskLevel == 'high'
                  ? AppTheme.warning
                  : AppTheme.textSecondary,
              fontSize: 11,
            ),
          ),
          if (approval.workspace?.isNotEmpty == true) ...[
            const SizedBox(height: 4),
            Text(
              'Workspace: ${approval.workspace}',
              maxLines: 2,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(
                color: AppTheme.textSecondary,
                fontSize: 11,
              ),
            ),
          ],
          if (approval.locations.isNotEmpty) ...[
            const SizedBox(height: 6),
            Text(
              approval.locations.join('\n'),
              maxLines: 3,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(
                color: AppTheme.textSecondary,
                fontSize: 12,
                fontFamily: 'monospace',
              ),
            ),
          ],
          if ((approval.commandOrPath ?? '').isNotEmpty ||
              (approval.rawInput['CommandLine'] is String &&
                  (approval.rawInput['CommandLine'] as String).isNotEmpty)) ...[
            const SizedBox(height: 6),
            Text(
              '\$ ${approval.commandOrPath ?? approval.rawInput['CommandLine']}',
              maxLines: 2,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(
                color: AppTheme.textSecondary,
                fontSize: 12,
                fontFamily: 'monospace',
              ),
            ),
          ],
          const SizedBox(height: 12),
          if (approval.status == ApprovalStatus.pending)
            Row(
              children: [
                Expanded(
                  child: OutlinedButton(
                    onPressed: isBusy ? null : onReject,
                    style: OutlinedButton.styleFrom(
                      foregroundColor: AppTheme.danger,
                      side: const BorderSide(color: AppTheme.danger),
                      minimumSize: const Size.fromHeight(44),
                      shape: RoundedRectangleBorder(
                        borderRadius: BorderRadius.circular(10),
                      ),
                    ),
                    child: const Text('Reject'),
                  ),
                ),
                const SizedBox(width: 10),
                Expanded(
                  child: ElevatedButton(
                    onPressed: isBusy
                        ? null
                        : () async {
                            if (approval.requiresConfirmation) {
                              final confirmed = await showDialog<bool>(
                                context: context,
                                builder: (context) => AlertDialog(
                                  title: const Text('Sensitive action'),
                                  content: Text(
                                    'This is classified ${approval.riskLevel} risk. Approve this action for Antigravity to continue?',
                                  ),
                                  actions: [
                                    TextButton(
                                      onPressed: () =>
                                          Navigator.pop(context, false),
                                      child: const Text('Cancel'),
                                    ),
                                    FilledButton(
                                      onPressed: () =>
                                          Navigator.pop(context, true),
                                      child: const Text('Confirm approval'),
                                    ),
                                  ],
                                ),
                              );
                              if (confirmed != true) return;
                            }
                            onApprove();
                          },
                    style: ElevatedButton.styleFrom(
                      backgroundColor: AppTheme.success,
                      foregroundColor: Colors.black,
                      minimumSize: const Size.fromHeight(44),
                      shape: RoundedRectangleBorder(
                        borderRadius: BorderRadius.circular(10),
                      ),
                    ),
                    child: Text(isBusy ? 'Sending…' : 'Approve'),
                  ),
                ),
              ],
            ),
        ],
      ),
    );
  }
}
