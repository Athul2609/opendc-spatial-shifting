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

package org.opendc.simulator.compute.scheduler.scoring

import org.opendc.simulator.compute.task.SimTask

/**
 * A [TaskScorer] that favours the region with the cleanest energy over the run of the task (P2): a region scores
 * `nowWeight * carbonNow + forecastWeight * carbonForecast`, where the forecast is the time-weighted mean carbon
 * intensity of the region from now until the task is expected to finish, `now + task.duration`.
 *
 * The forecast is looked up once per carbon trace ([CarbonSite.carbonKey]) for each placement attempt.
 *
 * @param nowWeight The weight of the current carbon intensity in the score.
 * @param forecastWeight The weight of the mean carbon intensity over the run of the task in the score.
 * @param noise What the scorer gets wrong about durations and forecasts, or null to know them exactly. With noise, the
 *   run is the duration the scorer believes the task has, and the forecast has an error.
 */
public class DurationCarbonScorer(
    private val nowWeight: Double = 1.0,
    private val forecastWeight: Double = 1.0,
    private val noise: PlacementNoise? = null,
) : TaskScorer {
    /** The forecasts of the current placement attempt, by carbon key. */
    private val means = HashMap<Any, Double>()

    override fun begin(task: SimTask) {
        means.clear()
    }

    override fun score(
        site: CarbonSite,
        task: SimTask,
    ): Double {
        val forecast = if (forecastWeight == 0.0) 0.0 else forecastWeight * mean(site, task)
        return nowWeight * site.carbonIntensity + forecast
    }

    private fun mean(
        site: CarbonSite,
        task: SimTask,
    ): Double =
        means.getOrPut(site.carbonKey) {
            val duration = noise?.perceivedDuration(task) ?: task.duration.toMsLong()
            site.meanCarbonIntensity(maxOf(0L, duration), noise?.forecastError(site.carbonKey))
        }

    override fun toString(): String = "DurationCarbonScorer"
}
