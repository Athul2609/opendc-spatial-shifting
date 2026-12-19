/*
 * Copyright (c) 2025 AtLarge Research
 *
 * Permission is hereby granted, free of charge, to any person obtaining a copy
 * of this software and associated documentation files (the "Software"), to deal
 * in the Software without restriction, including without limitation the rights
 * to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
 * copies of the Software, and to permit persons to whom the Software is
 * furnished to do so, subject to the following conditions:
 *
 * The above copyright notice and this permission notice shall be included in all
 * copies or substantial portions of the Software.
 *
 * THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
 * IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
 * FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
 * AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
 * LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
 * OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
 * SOFTWARE.
 */

package org.opendc.sdk.model.scheduler

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import org.opendc.sdk.model.validation.Validatable
import org.opendc.sdk.model.validation.ValidationIssue

/**
 * A region picker of the region scheduler: scores the regions with room for each task, and the region with the lowest
 * score wins.
 */
@Serializable
public sealed interface TaskScorerSpec : Validatable {
    override fun validate(): List<ValidationIssue> = emptyList()
}

/**
 * Scores a region by its carbon intensity over the run of the task (P2):
 * `nowWeight * carbonNow + forecastWeight * carbonForecast`, where the forecast is the time-weighted mean intensity
 * from now until now plus the duration of the task.
 *
 * @property nowWeight The weight of the current carbon intensity.
 * @property forecastWeight The weight of the mean carbon intensity over the run of the task.
 * @property noise What the picker gets wrong about durations and forecasts, or null to know them exactly.
 */
@Serializable
@SerialName("durationCarbon")
public data class DurationCarbonScorerSpec(
    public val nowWeight: Double = 1.0,
    public val forecastWeight: Double = 1.0,
    public val noise: PlacementNoiseSpec? = null,
) : TaskScorerSpec {
    override fun validate(): List<ValidationIssue> =
        buildList {
            if (!nowWeight.isFinite()) add(ValidationIssue("nowWeight", "must be finite"))
            if (!forecastWeight.isFinite()) add(ValidationIssue("forecastWeight", "must be finite"))
            addAll(noise?.validate().orEmpty())
        }
}

/** A region scores its carbon intensity now: the task goes where the energy is cleanest now (P1, greedy). */
@Serializable
@SerialName("greedyCarbon")
public data object GreedyCarbonScorerSpec : TaskScorerSpec

/**
 * What a carbon-aware picker gets wrong, to test how robust it is. Only its placement decisions see the noise: tasks
 * run for their true duration and the energy is as clean as the carbon trace says.
 *
 * @property durationSigma The picker sees each task's duration multiplied by a factor drawn from a lognormal
 *   distribution with mean 1 and this sigma, fixed per task. 0 for exact durations.
 * @property forecastError For lead time L hours, the picker's forecast of a true intensity x is
 *   `x * (1 + forecastError * (L / 24) * d)`, never below 0, with d = +1 or -1 drawn per region and per hour in which
 *   the forecast is made. A fraction: 0.1 is 10 %. 0 for exact forecasts.
 * @property seed The seed of every draw: pickers with the same seed see the same noise.
 */
@Serializable
public data class PlacementNoiseSpec(
    public val durationSigma: Double = 0.0,
    public val forecastError: Double = 0.0,
    public val seed: Long = 42,
) : Validatable {
    override fun validate(): List<ValidationIssue> =
        buildList {
            if (!durationSigma.isFinite() || durationSigma < 0) {
                add(
                    ValidationIssue("noise.durationSigma", "must be finite and not negative"),
                )
            }
            if (!forecastError.isFinite() || forecastError < 0) {
                add(
                    ValidationIssue("noise.forecastError", "must be finite and not negative"),
                )
            }
        }
}

/**
 * A carbon-blind random order (P0-random): for each task every region gets a number drawn uniformly from [0, 1),
 * derived from [seed], the task's id and the region's key; the lowest is tried first. The same seed gives the same
 * placements.
 *
 * @property seed The seed of every draw.
 */
@Serializable
@SerialName("randomOrder")
public data class RandomOrderScorerSpec(
    public val seed: Long = 0,
) : TaskScorerSpec
