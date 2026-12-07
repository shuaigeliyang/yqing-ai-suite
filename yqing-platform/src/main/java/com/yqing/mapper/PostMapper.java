package com.yqing.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.yqing.entity.CommunityPost;
import org.apache.ibatis.annotations.Mapper;

@Mapper
public interface PostMapper extends BaseMapper<CommunityPost> {
}
