package com.yqing.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.yqing.entity.ContentItem;
import org.apache.ibatis.annotations.Mapper;

@Mapper
public interface ContentMapper extends BaseMapper<ContentItem> {
}
