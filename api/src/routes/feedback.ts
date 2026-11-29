import { Router } from "express";
import { z } from "zod";
import { authGuard, requireRole, route, HttpError } from "../middleware.js";
import { callModel } from "../model.js";
import { feedbackQueueService } from "../services/feedbackQueue.js";
import { auditService } from "../services/auditService.js";

export const feedbackRouter = Router();
feedbackRouter.use(authGuard);

/**
 * GET /feedback/stats
 * View status of the closed-loop retraining queue and current adapter version.
 */
feedbackRouter.get(
  "/stats",
  route(async (req, res) => {
    const orgId = req.user!.organizationId;
    const stats = await feedbackQueueService.getStats(orgId);
    res.json(stats);
  })
);

/**
 * POST /feedback/retrain
 * Triggers site-specific adapter retraining from queued feedback samples.
 * Restricted to Admins and Owners.
 */
feedbackRouter.post(
  "/retrain",
  requireRole("owner", "admin"),
  route(async (req, res) => {
    const orgId = req.user!.organizationId;
    const samples = await feedbackQueueService.pullDecryptedQueue(orgId);

    if (samples.length === 0) {
      throw new HttpError(400, "No pending feedback samples in queue to retrain.");
    }

    const fpCount = samples.filter((s) => s.label === "BENIGN").length;
    const tpCount = samples.filter((s) => s.label === "MALICIOUS").length;

    let weightsJson: string;
    let metrics: Record<string, unknown> = {};
    try {
      const featureSamples = samples.map((s) =>
        Array.isArray(s.features)
          ? Object.fromEntries(s.features.map((v, idx) => [`f${idx}`, Number(v) || 0]))
          : s.features,
      );
      const numericLabels = samples.map((s) => (s.label === "BENIGN" ? 0 : 1));

      const response = await callModel<{
        ok: boolean;
        tenant_id: string;
        metrics: Record<string, unknown>;
        weights_json: string;
      }>("/v1/adapt/calibrate", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          tenant_id: orgId,
          samples: featureSamples,
          labels: numericLabels,
        }),
      });

      weightsJson = response.weights_json;
      metrics = response.metrics;
    } catch (err) {
      if (err instanceof HttpError) throw err;
      throw new HttpError(500, `Adapter calibration failed: ${(err as Error).message}`);
    }

    const flowIds = samples.map((s) => s.id);
    await feedbackQueueService.commitAdaptedBatch({
      orgId,
      flowIds,
      weightsJson,
      fpCount,
      tpCount,
    });

    void auditService.log(req, {
      organizationId: orgId,
      actorId: req.user!.id,
      actorEmail: req.user!.email,
      actorRole: req.user!.role,
      action: "SITE_ADAPTER_RETRAINED",
      resourceType: "TenantAdapter",
      resourceId: orgId,
      details: {
        samplesAdapted: samples.length,
        falsePositives: fpCount,
        trueAttacks: tpCount,
      },
    });

    res.json({
      success: true,
      samplesAdapted: samples.length,
      falsePositives: fpCount,
      trueAttacks: tpCount,
      metrics,
    });
  })
);
