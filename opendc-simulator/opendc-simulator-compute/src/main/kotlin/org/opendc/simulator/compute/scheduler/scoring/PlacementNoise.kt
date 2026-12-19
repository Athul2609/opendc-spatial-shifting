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
import java.time.InstantSource
import java.util.SplittableRandom
import java.util.function.LongToDoubleFunction
import kotlin.math.exp
import kotlin.math.ln
import kotlin.math.roundToLong
import kotlin.math.sqrt

/**
 * What a carbon-aware [TaskScorer] gets wrong about the future: the duration it believes a task has, and the error in
 * its carbon forecasts. The task still runs for its true duration and the energy is still as clean as the trace says;
 * only the placement decisions see the noise.
 */
public interface PlacementNoise {
    /** The duration in ms the scheduler believes [task] has. */
    public fun perceivedDuration(task: SimTask): Long

    /**
     * The error of a forecast made now for the region identified by [key]: the factor the true intensity is
     * multiplied by, by lead time in whole hours; or null for an exact forecast.
     */
    public fun forecastError(key: Any): LongToDoubleFunction?
}

/**
 * Random [PlacementNoise], reproducible from [seed]: two schedulers with the same seed see the same noise for the
 * same task and the same forecast.
 *
 * - **Durations**: each task's duration is multiplied by a factor drawn from a lognormal distribution with mean 1,
 *   `exp(sigma * z - sigma^2 / 2)` with z standard normal and sigma = [durationSigma]. The factor is fixed per task id.
 * - **Forecasts**: for lead time L hours, a true intensity x is forecast as `x * (1 + forecastError * (L / 24) * d)`,
 *   never below 0, where the direction d is +1 or -1 at random. One direction holds for a whole forecast: it is drawn
 *   per region and per hour in which the forecast is made, so a forecast leans high or low and drifts further with
 *   lead time, and the current hour (L = 0) is exact.
 *
 * @param clock The simulation clock, which tells in which hour a forecast is made.
 * @param seed The seed of every random draw.
 * @param durationSigma The sigma of the lognormal duration factor; 0 for exact durations.
 * @param forecastError The forecast error per 24 hours of lead time, as a fraction (0.1 is 10 %); 0 for exact
 *   forecasts.
 */
public class RandomPlacementNoise(
    private val clock: InstantSource,
    private val seed: Long,
    private val durationSigma: Double = 0.0,
    private val forecastError: Double = 0.0,
) : PlacementNoise {
    init {
        require(durationSigma >= 0 && durationSigma.isFinite()) { "durationSigma must be finite and not negative" }
        require(forecastError >= 0 && forecastError.isFinite()) { "forecastError must be finite and not negative" }
    }

    // The last task asked about, since a scorer asks several times while placing one task
    private var lastTask: SimTask? = null
    private var lastDuration = 0L

    override fun perceivedDuration(task: SimTask): Long {
        val duration = task.duration.toMsLong()
        if (durationSigma == 0.0) {
            return duration
        }
        if (task !== lastTask) {
            lastTask = task
            lastDuration = (duration * durationFactor(task.id)).roundToLong()
        }
        return lastDuration
    }

    /** The lognormal factor of the task with [id]: mean 1, sigma [durationSigma]. */
    public fun durationFactor(id: Int): Double {
        val z = gaussian(SplittableRandom(mixSeed(seed, DURATION_STREAM, id.toLong())))
        return exp(durationSigma * z - durationSigma * durationSigma / 2)
    }

    override fun forecastError(key: Any): LongToDoubleFunction? {
        if (forecastError == 0.0) {
            return null
        }
        val hour = Math.floorDiv(clock.millis(), HOUR_MS)
        val direction = if (SplittableRandom(mixSeed(seed, key.hashCode().toLong(), hour)).nextBoolean()) 1.0 else -1.0
        return LongToDoubleFunction { lead -> maxOf(0.0, 1.0 + forecastError * (lead / 24.0) * direction) }
    }

    override fun toString(): String = "RandomPlacementNoise(durationSigma=$durationSigma, forecastError=$forecastError, seed=$seed)"

    private companion object {
        const val HOUR_MS = 60L * 60L * 1000L
        const val DURATION_STREAM = 0x5DEECE66DL

        /** A standard normal draw (Box-Muller). */
        fun gaussian(random: SplittableRandom): Double {
            val u1 = 1.0 - random.nextDouble() // in (0, 1], so the log is finite
            val u2 = random.nextDouble()
            return sqrt(-2.0 * ln(u1)) * kotlin.math.cos(2.0 * Math.PI * u2)
        }
    }
}
