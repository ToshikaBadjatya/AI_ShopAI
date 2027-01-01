package com.shopai.android.data.model

/**
 * Translates between the page's [UserProfile] and the server's field map.
 * Values are personal data: nothing here logs them.
 */
object ProfileFields {

    /** The page's profile as the server's column names and types. */
    fun toFields(profile: UserProfile): Map<String, Any?> = mapOf(
        "height" to profile.height,
        "body_type" to profile.bodyType,
        "colors_that_work" to profile.favoriteColors,
        "preferred_styles" to profile.styles,
        "gender" to profile.gender,
        "size_top" to profile.sizeTop,
        "size_bottom" to profile.sizeBottom,
        "size_shoe" to profile.sizeShoe
    )

    /** What the server holds, flattened out of its categories and turned into page values. */
    fun fromContext(context: ProfileContextResponse, base: UserProfile): UserProfile {
        val flat = context.known.values.flatMap { it.entries }.associate { it.key to it.value }
        return base.copy(
            height = text(flat["height"]) ?: base.height,
            bodyType = text(flat["body_type"]) ?: base.bodyType,
            favoriteColors = list(flat["colors_that_work"]) ?: base.favoriteColors,
            styles = list(flat["preferred_styles"]) ?: base.styles,
            gender = text(flat["gender"]) ?: base.gender,
            sizeTop = text(flat["size_top"]) ?: base.sizeTop,
            sizeBottom = text(flat["size_bottom"]) ?: base.sizeBottom,
            sizeShoe = text(flat["size_shoe"]) ?: base.sizeShoe
        )
    }

    /**
     * Only what differs from the server's copy, so an old value on this phone
     * never overwrites a newer one. Clearing a field sends its empty form.
     */
    fun changes(current: UserProfile, server: UserProfile): Map<String, Any?> {
        val now = toFields(current)
        val then = toFields(server)
        return now.filter { (key, value) -> value != then[key] }
    }

    private fun text(value: Any?): String? = when (value) {
        null -> null
        is Double -> if (value == Math.floor(value)) value.toLong().toString() else value.toString()
        else -> value.toString()
    }

    private fun list(value: Any?): List<String>? =
        (value as? List<*>)?.map { it.toString() }
}
